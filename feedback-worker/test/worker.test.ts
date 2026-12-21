import { createExecutionContext, createScheduledController, runInDurableObject, waitOnExecutionContext } from "cloudflare:test";
import { env, exports } from "cloudflare:workers";
import { afterEach, describe, expect, it, vi } from "vitest";
import worker, { expiresSoon, networkOf, reminders } from "../src";
import type { Reservation } from "../src/gate";
import {
  BUNDLE_BYTES_MAX,
  CONTEXT_BYTES_MAX,
  DAY_MS,
  EXPIRY_DAYS,
  EXPIRY_WARN_DAYS,
  FRAME_BYTES_MAX,
  R2_OPERATIONS_MAX,
  R2_WINDOW_DAYS,
  REGISTRATIONS_PER_NETWORK,
  STORED_BYTES_MAX,
  STORED_BYTES_WARN,
  TRACE_BYTES_MAX,
  UPLOADS_PER_DAY,
  UPLOADS_PER_HUB,
  UPLOADS_PER_NETWORK,
} from "../src/limits";
import { issueToken } from "../src/token";

const ORIGIN = "https://feedback.example";
const jpegOf = (width: number, height: number, extra: number[] = []) =>
  new Uint8Array([0xff, 0xd8, 0xff, 0xc0, 0, 11, 8, height >> 8, height & 0xff, width >> 8, width & 0xff, 1, 1, 0x11, 0, ...extra, 0xff, 0xd9]);
const JPEG = jpegOf(16, 16);

const GZIP = new Uint8Array([0x1f, 0x8b, 0x08, ...Array<number>(17).fill(0)]);
const BOUNDARY = "pg0123456789abcdef";
const BUNDLE = `multipart/form-data; boundary=${BOUNDARY}`;
const part = (name: string, bytes: Uint8Array, filename = name) => [name, bytes, filename] as const;
const bundleOf = (...parts: (readonly [string, Uint8Array, string])[]) => {
  const text = (value: string) => [...new TextEncoder().encode(value)];
  return new Uint8Array([
    ...parts.flatMap(([name, bytes, filename]) => [
      ...text(`--${BOUNDARY}\r\nContent-Disposition: form-data; name="${name}"${filename ? `; filename="${filename}"` : ""}\r\n\r\n`),
      ...bytes,
      ...text("\r\n"),
    ]),
    ...text(`--${BOUNDARY}--\r\n`),
  ]);
};

const callWorker = (request: Parameters<typeof worker.fetch>[0], bindings: Env, context = createExecutionContext()) =>
  worker.fetch(request, bindings, context);

const details = (frame: string, changes: Record<string, unknown> = {}) => ({
  print: "aaaaaaaaaaaa",
  frame,
  label: "good",
  kind: "spaced",
  score: 0.12,
  threshold: 0.75,
  ts: 1_791_000_000,
  version: "2.6.0",
  provider: "moonraker",
  printer: "Voron 2.4",
  ...changes,
});

const frameId = (index: number) => index.toString(16).padStart(12, "0");

const register = (address: string, headers: Record<string, string> = { "Content-Type": "application/json" }) =>
  exports.default.fetch(`${ORIGIN}/register`, { method: "POST", headers: { "CF-Connecting-IP": address, ...headers }, body: "{}" });

const frameRequest = (token: string, address: string, frame: string, body: Uint8Array = JPEG, changes: Record<string, unknown> = {}, contentType = "image/jpeg") =>
  new Request<unknown, IncomingRequestCfProperties>(`${ORIGIN}/frame`, {
    method: "PUT",
    headers: {
      Authorization: `Bearer ${token}`,
      "CF-Connecting-IP": address,
      "Content-Type": contentType,
      "Content-Length": String(body.byteLength),
      "X-Frame": JSON.stringify(details(frame, changes)).replace(/[\u0080-\uffff]/g, (unit) => `\\u${unit.charCodeAt(0).toString(16).padStart(4, "0")}`),
    },
    body,
  });

const upload = (token: string, address: string, frame: string, body: Uint8Array = JPEG, changes: Record<string, unknown> = {}, contentType = "image/jpeg") =>
  exports.default.fetch(frameRequest(token, address, frame, body, changes, contentType));

type PendingPut = { key: string; finish: (error?: Error) => Promise<void> };

const holdingPuts = (bucket: R2Bucket) => {
  const pending: PendingPut[] = [];
  const held = new Proxy(bucket, {
    get(target, property) {
      const value = Reflect.get(target, property);
      if (property !== "put") return typeof value === "function" ? value.bind(target) : value;
      return (key: string, body: Uint8Array, options: R2PutOptions) =>
        new Promise((resolve, reject) =>
          pending.push({ key, finish: async (error) => (error ? reject(error) : resolve(await target.put(key, body, options))) }),
        );
    },
  });
  return { bucket: held, pending };
};

const countingCalls = (bucket: R2Bucket, method: "put" | "list" | "head") => {
  const calls: unknown[][] = [];
  const counted = new Proxy(bucket, {
    get(target, property) {
      const value = Reflect.get(target, property);
      if (typeof value !== "function") return value;
      return (...args: unknown[]) => {
        if (property === method) calls.push(args);
        return value.apply(target, args);
      };
    },
  });
  return { bucket: counted, calls };
};

const until = async (condition: () => boolean) => {
  while (!condition()) await new Promise((resolve) => setTimeout(resolve, 1));
};

const gateState = () =>
  runInDurableObject(env.GATE.getByName("gate"), (_gate, state) => ({
    rows: state.storage.sql.exec<{ scope: string; key: string; n: number }>("SELECT scope, key, n FROM counts ORDER BY scope, key").toArray(),
    stored: state.storage.kv.get<number>("stored_bytes") ?? 0,
  }));

const hubCount = async (hub: string) => (await gateState()).rows.find(({ scope, key }) => scope === "hub" && key === hub)?.n;

const NEW = { bytes: 10, uploads: 1, day: new Date().toISOString().slice(0, 10), recountBeganAt: 0 };

const code = async (response: Response) => ((await response.json()) as { code: string }).code;

describe("registration", () => {
  it("issues a token the Worker accepts, and limits how many one network can take in a day", async () => {
    const responses = [];
    for (let attempt = 0; attempt <= REGISTRATIONS_PER_NETWORK; attempt += 1) responses.push(await register("203.0.113.1"));
    const { token } = (await responses[0].json()) as { token: string };
    expect(responses.slice(0, -1).map((response) => response.status)).toEqual(Array(REGISTRATIONS_PER_NETWORK).fill(201));
    expect((await upload(token, "203.0.113.1", frameId(1))).status).toBe(201);

    const refused = responses.at(-1)!;
    expect(refused.status).toBe(429);
    expect(Number(refused.headers.get("Retry-After"))).toBeGreaterThan(0);
    const body = (await refused.json()) as { code: string; retry_at: number };
    expect(body.code).toBe("network_daily");
    expect(body.retry_at * 1000).toBeGreaterThan(Date.now());
    expect((await register("203.0.113.2")).status).toBe(201);
  });

  it("counts an IPv6 network by its /48, the most one site is routed", () => {
    expect(networkOf("2001:db8:1:2:aaaa:bbbb:cccc:dddd")).toBe(networkOf("2001:db8:1:ffff::1"));
    expect(networkOf("2001:db8:1::")).toBe(networkOf("2001:db8:1:2::1"));
    expect(networkOf("2001:db8:2:2::1")).not.toBe(networkOf("2001:db8:1:2::1"));
    expect(networkOf("198.51.100.7")).toBe("198.51.100.7");
  });

  it("counts a network under a keyed hash, so no address is stored", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    expect((await register("203.0.113.77")).status).toBe(201);
    expect((await upload(token, "2001:db8:77:1::1", frameId(77))).status).toBe(201);
    const keys = await runInDurableObject(env.GATE.getByName("gate"), (_gate, state) =>
      state.storage.sql.exec<{ scope: string; key: string }>("SELECT scope, key FROM counts").toArray(),
    );
    const networks = keys.filter(({ scope }) => scope === "registrations" || scope === "network").map(({ key }) => key);
    expect(networks.length).toBeGreaterThan(1);
    expect(networks.every((key) => /^[0-9a-f]{64}$/.test(key))).toBe(true);
    expect(JSON.stringify(keys)).not.toMatch(/203\.0\.113|2001:db8/);
  });

  it("turns away a request a web page could send from a visitor's browser, without counting it", async () => {
    const fromAPage = [
      await register("203.0.113.3", { "Content-Type": "text/plain" }),
      await register("203.0.113.3", { "Content-Type": "application/json", Origin: "https://elsewhere.example" }),
    ];
    for (let attempt = 0; attempt < REGISTRATIONS_PER_NETWORK; attempt += 1) fromAPage.push(await register("203.0.113.3", { "Content-Type": "text/plain" }));
    expect(fromAPage.map((response) => response.status)).toEqual(Array(fromAPage.length).fill(403));
    expect(await code(fromAPage[0])).toBe("browser");
    expect((await register("203.0.113.3")).status).toBe(201);
  });
});

describe("uploading a frame", () => {
  it("takes a single bed photo without defect labels, scores or a bundle", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const bed = { kind: "bed", bed_state: "clear", capture_stage: "before", label: undefined, score: undefined, threshold: undefined };
    const put = (changes = {}) => upload(token, "203.0.113.10", frameId(2), JPEG, { ...bed, ...changes });
    expect((await put({ label: "good" })).status).toBe(400);
    expect((await put({ bed_state: "empty" })).status).toBe(400);
    expect((await put({ capture_stage: undefined })).status).toBe(400);
    expect((await upload(token, "203.0.113.10", frameId(2), bundleOf(part("frame", JPEG), part("trace", GZIP)), bed, BUNDLE)).status).toBe(400);
    expect((await put()).status).toBe(201);
    const stored = await env.FRAMES.get(token.split(".")[0] + "/aaaaaaaaaaaa/" + frameId(2) + ".jpg");
    expect(stored!.customMetadata).toMatchObject({ kind: "bed", bed_state: "clear", capture_stage: "before" });
  });

  it("stores the JPEG under the hub and print with its labels", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const response = await upload(token, "203.0.113.10", frameId(2), JPEG, { label: "failure", kind: "alert", printer: "Prusa MK4" });
    expect(response.status).toBe(201);

    const stored = await env.FRAMES.get(`${token.split(".")[0]}/aaaaaaaaaaaa/${frameId(2)}.jpg`);
    expect(new Uint8Array(await stored!.arrayBuffer())).toEqual(JPEG);
    expect(stored!.httpMetadata?.contentType).toBe("image/jpeg");
    expect(stored!.customMetadata).toMatchObject({ label: "failure", kind: "alert", score: "0.12", printer: "Prusa MK4", version: "2.6.0" });
  });

  it("stores what was true when the frame was scored, and still takes a frame from a hub that sends none of it", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const scored = {
      kind: "streak",
      model: "standard",
      runtime: "onnx",
      tiled: true,
      streak: 2,
      status: "printing",
      progress: 41.5,
      alert_window: true,
      consecutive: 3,
      cooldown_s: 60,
      on_defect: "pause",
      outcome: "cancelled",
      alert: frameId(8402),
    };
    expect((await upload(token, "203.0.113.18", frameId(8400), JPEG, scored)).status).toBe(201);
    expect((await env.FRAMES.head(`${hub}/aaaaaaaaaaaa/${frameId(8400)}.jpg`))!.customMetadata).toMatchObject({
      kind: "streak",
      model: "standard",
      runtime: "onnx",
      tiled: "true",
      streak: "2",
      status: "printing",
      progress: "41.5",
      alert_window: "true",
      consecutive: "3",
      cooldown_s: "60",
      on_defect: "pause",
      outcome: "cancelled",
      alert: frameId(8402),
    });
    expect((await upload(token, "203.0.113.18", frameId(8401), JPEG, { kind: "spike", status: "preparing" })).status).toBe(201);
    expect((await env.FRAMES.head(`${hub}/aaaaaaaaaaaa/${frameId(8401)}.jpg`))!.customMetadata).toMatchObject({ status: "preparing" });
    expect((await upload(token, "203.0.113.18", frameId(8402), JPEG, { kind: "alert", action: "pause", resumed: false })).status).toBe(201);
    expect((await env.FRAMES.head(`${hub}/aaaaaaaaaaaa/${frameId(8402)}.jpg`))!.customMetadata).toMatchObject({ action: "pause", resumed: "false" });

    expect((await upload(token, "203.0.113.18", frameId(8403))).status).toBe(201);
    expect(Object.keys((await env.FRAMES.head(`${hub}/aaaaaaaaaaaa/${frameId(8403)}.jpg`))!.customMetadata!).sort()).toEqual(
      ["kind", "label", "printer", "provider", "score", "threshold", "ts", "version"],
    );
  });

  it("turns away scoring context that is not of its kind", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const bad = [
      { streak: -1 },
      { streak: 1.5 },
      { tiled: "yes" },
      { status: "melting" },
      { progress: 101 },
      { alert_window: "false" },
      { consecutive: 31 },
      { cooldown_s: -1 },
      { on_defect: "explode" },
      { outcome: "abandoned" },
      { alert: "../escape" },
      { action: "paused" },
      { resumed: "true" },
      { model: "x".repeat(21) },
      { runtime: "onnx\r\nx-amz-meta-label: failure" },
    ];
    const refusals = [];
    for (const [index, changes] of bad.entries()) refusals.push(await upload(token, "203.0.113.19", frameId(8500 + index), JPEG, changes));
    expect(refusals.map((response) => response.status)).toEqual(Array(bad.length).fill(400));
    expect(await hubCount(token.split(".")[0])).toBeUndefined();
  });

  it("takes a frame the reviewer added from the print's recording", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    expect((await upload(token, "203.0.113.16", frameId(9), JPEG, { label: "failure", kind: "added" })).status).toBe(201);
    expect((await upload(token, "203.0.113.16", frameId(10), JPEG, { kind: "scrubbed" })).status).toBe(400);
  });

  it("turns away a made-up token, an oversized body, a file that is not a JPEG and unknown labels", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const forged = `${"0".repeat(32)}.${"0".repeat(64)}`;
    const refusals = [
      await upload(forged, "203.0.113.11", frameId(3)),
      await upload("nonsense", "203.0.113.11", frameId(3)),
      await upload(token, "203.0.113.11", frameId(3), new Uint8Array(FRAME_BYTES_MAX + 1).fill(0xff)),
      await upload(token, "203.0.113.11", frameId(3), new Uint8Array([0x89, 0x50, 0x4e, 0x47])),
      await upload(token, "203.0.113.11", frameId(3), JPEG, { label: "maybe" }),
      await upload(token, "203.0.113.11", "../escape", JPEG),
    ];
    expect(refusals.map((response) => response.status)).toEqual([401, 401, 413, 415, 400, 400]);
    expect(await Promise.all(refusals.map(code))).toEqual(["token", "token", "too_large", "not_jpeg", "details", "details"]);
    expect((await env.FRAMES.list({ prefix: token.split(".")[0] })).objects).toEqual([]);
  });

  it("turns away a label holding a control character", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const labels = ["printer", "provider", "version"];
    const refusals = [];
    for (const [index, name] of labels.entries()) {
      for (const bad of ["a\u0000b", "a\r\nx-amz-meta-label: failure", "tab\there", "=?utf-8?q?=1B[2J=0Ainjected?=", "=?utf-8?b?G1sySg==?="]) {
        refusals.push(await upload(token, "203.0.113.15", frameId(8000 + index), JPEG, { [name]: bad }));
      }
    }
    expect(refusals.map((response) => response.status)).toEqual(Array(refusals.length).fill(400));
    expect((await upload(token, "203.0.113.15", frameId(8010), JPEG, { printer: "Prusa MK4 \u00e9\u4e2d" })).status).toBe(201);
  });

  it("turns away junk that only starts like a JPEG, without taking quota for it", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const junk = [
      new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3, 4]),
      new Uint8Array([...jpegOf(16, 16).slice(0, -2), 0, 0]),
      new Uint8Array([0xff, 0xd8, 0xff, 0xd9]),
      new Uint8Array([0xff, 0xd8, 0xff, 0xc0, 0xff, 0xd9]),
      new Uint8Array([0xff, 0xd8, 0xff, 0xda, 0, 2, 0xff, 0xd9, 0, 0, 0, 0, 0, 0]),
      jpegOf(0, 16),
      jpegOf(16, 0),
      jpegOf(4097, 4096),
    ];
    const refusals = [];
    for (const [index, body] of junk.entries()) refusals.push(await upload(token, "203.0.113.16", frameId(8100 + index), body));

    expect(refusals.map((response) => response.status)).toEqual(Array(junk.length).fill(415));
    expect(await hubCount(token.split(".")[0])).toBeUndefined();
    for (const [width, height] of [[4096, 4096], [1, 1], [640, 480]]) {
      expect((await upload(token, "203.0.113.16", frameId(8200 + width), jpegOf(width, height, [1, 2, 3]))).status).toBe(201);
    }
  });

  it("counts a label's length in characters, as the hub trims it, so 80 emoji fit and 81 do not", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const emoji = "\u{1F600}";
    expect((await upload(token, "203.0.113.17", frameId(8300), JPEG, { printer: emoji.repeat(80) })).status).toBe(201);
    expect(await code(await upload(token, "203.0.113.17", frameId(8301), JPEG, { printer: emoji.repeat(81) }))).toBe("details");
    expect((await upload(token, "203.0.113.17", frameId(8302), JPEG, { printer: `${"x".repeat(79)}${emoji}` })).status).toBe(201);
    expect(await code(await upload(token, "203.0.113.17", frameId(8303), JPEG, { printer: "x".repeat(81) }))).toBe("details");
  });

  it("stops one hub at its daily limit and leaves other hubs alone", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    for (let sent = 0; sent < UPLOADS_PER_HUB; sent += 1) {
      expect((await upload(token, "203.0.113.12", frameId(100 + sent))).status).toBe(201);
    }
    const refused = await upload(token, "203.0.113.12", frameId(999));
    expect(refused.status).toBe(429);
    expect(await code(refused)).toBe("hub_daily");
    expect((await upload(await issueToken(env.TOKEN_SECRET), "203.0.113.12", frameId(1000))).status).toBe(201);
  });

  it("answers a frame that is already stored without writing it again", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const key = `${hub}/aaaaaaaaaaaa/${frameId(2000)}.jpg`;
    expect((await upload(token, "203.0.113.13", frameId(2000))).status).toBe(201);
    const stored = await env.FRAMES.head(key);
    const before = await gateState();

    const resent = countingCalls(env.FRAMES, "put");
    for (let attempt = 0; attempt < 50; attempt += 1) {
      const body = jpegOf(16, 16, [attempt]);
      const response = await callWorker(frameRequest(token, "203.0.113.13", frameId(2000), body, { label: "failure", printer: `rewrite ${attempt}` }), { ...env, FRAMES: resent.bucket });
      expect(response.status).toBe(201);
    }

    expect(resent.calls).toEqual([]);
    expect(await gateState()).toEqual(before);
    const after = await env.FRAMES.head(key);
    expect([after!.etag, after!.uploaded, after!.customMetadata]).toEqual([stored!.etag, stored!.uploaded, stored!.customMetadata]);
  });

  it("lets a hub at its daily limit send a frame again", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    for (let sent = 0; sent < UPLOADS_PER_HUB - 1; sent += 1) await upload(token, "203.0.113.14", frameId(3000 + sent));
    for (let resent = 0; resent < 3; resent += 1) expect((await upload(token, "203.0.113.14", frameId(3000))).status).toBe(201);
    expect((await upload(token, "203.0.113.14", frameId(3998))).status).toBe(201);
    expect(await code(await upload(token, "203.0.113.14", frameId(3999)))).toBe("hub_daily");
    expect((await upload(token, "203.0.113.14", frameId(3000))).status).toBe(201);
  });

  it("stores a frame with its context and the print's trace as one object, counted as one upload at its full size", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const body = bundleOf(part("frame", JPEG), part("context", jpegOf(8, 8)), part("context", jpegOf(9, 9)), part("trace", GZIP));
    const before = await gateState();

    expect((await upload(token, "203.0.113.20", frameId(8600), body, { context_offsets: [15, 60.2] }, BUNDLE)).status).toBe(201);

    const stored = await env.FRAMES.get(`${hub}/aaaaaaaaaaaa/${frameId(8600)}.jpg`);
    expect(new Uint8Array(await stored!.arrayBuffer())).toEqual(body);
    expect(stored!.httpMetadata?.contentType).toBe(BUNDLE);
    expect(stored!.customMetadata).toMatchObject({ context_offsets: "15,60.2" });
    expect(await hubCount(hub)).toBe(1);
    expect((await gateState()).stored).toBe(before.stored + body.byteLength);

    const resent = countingCalls(env.FRAMES, "put");
    const again = frameRequest(token, "203.0.113.20", frameId(8600), body, { context_offsets: [15, 60.2] }, BUNDLE);
    expect((await callWorker(again, { ...env, FRAMES: resent.bucket })).status).toBe(201);
    expect(resent.calls).toEqual([]);
    expect(await hubCount(hub)).toBe(1);
    expect((await upload(token, "203.0.113.20", frameId(8601), bundleOf(part("frame", JPEG), part("trace", GZIP)), {}, BUNDLE)).status).toBe(201);
  });

  it("turns away a bundle that is not what a hub sends, without taking quota for it", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const context = { context_offsets: [15] };
    const bad: [Uint8Array, Record<string, unknown>, string, number, string][] = [
      [new Uint8Array([1, 2, 3]), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("context", JPEG)), context, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("frame", JPEG)), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("extra", JPEG)), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("trace", GZIP), part("trace", GZIP)), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG, "")), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("context", JPEG)), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG)), context, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("context", JPEG), part("context", JPEG), part("context", JPEG)), { context_offsets: [1, 2, 3] }, BUNDLE, 400, "details"],
      [bundleOf(part("frame", JPEG), part("context", jpegOf(16, 16, Array<number>(CONTEXT_BYTES_MAX).fill(0)))), context, BUNDLE, 413, "too_large"],
      [bundleOf(part("frame", JPEG), part("context", new Uint8Array([0x89, 0x50]))), context, BUNDLE, 415, "not_jpeg"],
      [bundleOf(part("frame", new Uint8Array([0x89, 0x50]))), {}, BUNDLE, 415, "not_jpeg"],
      [bundleOf(part("frame", JPEG), part("trace", GZIP.slice(0, 19))), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("trace", new Uint8Array(20))), {}, BUNDLE, 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG), part("trace", new Uint8Array([...GZIP, ...Array<number>(TRACE_BYTES_MAX).fill(0)]))), {}, BUNDLE, 413, "too_large"],
      [new Uint8Array(BUNDLE_BYTES_MAX + 1), {}, BUNDLE, 413, "too_large"],
      [JPEG, context, "image/jpeg", 400, "bad_bundle"],
      [bundleOf(part("frame", JPEG)), {}, `multipart/form-data; boundary="${BOUNDARY}"`, 415, "not_jpeg"],
    ];
    const refusals = [];
    for (const [index, [body, changes, contentType]] of bad.entries()) refusals.push(await upload(token, "203.0.113.21", frameId(8700 + index), body, changes, contentType));

    expect(refusals.map((response) => response.status)).toEqual(bad.map(([, , , status]) => status));
    expect(await Promise.all(refusals.map(code))).toEqual(bad.map(([, , , , refused]) => refused));
    expect(await hubCount(token.split(".")[0])).toBeUndefined();
    expect((await env.FRAMES.list({ prefix: token.split(".")[0] })).objects).toEqual([]);
  });

  it("answers closed when collection is switched off", async () => {
    const response = await callWorker(new Request(`${ORIGIN}/register`, { method: "POST" }), { ...env, ACCEPTING: "false" });
    expect(response.status).toBe(503);
    expect(await code(response)).toBe("closed");
  });
});

describe("two requests for one frame at once", () => {
  const PUT_REFUSED = new Error("put: Reduce your concurrent request rate for the same object. (10058)");

  const startRace = async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const racing = holdingPuts(env.FRAMES);
    const raced = { ...env, FRAMES: racing.bucket };
    const holder = callWorker(frameRequest(token, "203.0.113.60", frameId(7000), JPEG, { label: "good", printer: "first" }), raced).then(
      (response) => response.status,
      () => "failed",
    );
    await until(() => racing.pending.length === 1);
    const duplicate = await callWorker(frameRequest(token, "198.51.100.9", frameId(7000), jpegOf(16, 16, [9, 9]), { label: "failure", printer: "second" }), raced);
    return { hub, puts: racing.pending, holder, duplicate };
  };

  it("asks the second request to try again without writing, so the first send's bytes and labels stand and nothing is recorded as sent that is not stored", async () => {
    const { hub, puts, holder, duplicate } = await startRace();
    expect(duplicate.status).toBe(429);
    expect(await code(duplicate)).toBe("rate_limited");
    expect(Number(duplicate.headers.get("Retry-After"))).toBeGreaterThan(0);
    expect(puts).toHaveLength(1);
    await puts[0].finish();
    expect(await holder).toBe(201);

    const stored = await env.FRAMES.get(`${hub}/aaaaaaaaaaaa/${frameId(7000)}.jpg`);
    expect(stored!.size).toBe(JPEG.byteLength);
    expect(stored!.customMetadata).toMatchObject({ label: "good", printer: "first" });
    expect(await hubCount(hub)).toBe(1);
    const { stored: storedBytes } = await gateState();
    expect(storedBytes).toBe((await env.FRAMES.list()).objects.reduce((bytes, object) => bytes + object.size, 0));
  });

  it("takes the count back when the write fails", async () => {
    const { hub, puts, holder } = await startRace();
    await puts[0].finish(PUT_REFUSED);
    expect(await holder).toBe("failed");
    expect((await env.FRAMES.list({ prefix: hub })).objects).toEqual([]);
    expect(await hubCount(hub)).toBe(0);
  });

  it("keeps writing after the sender has gone, so a request cut off between the count and the write still stores the frame", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const racing = holdingPuts(env.FRAMES);
    const context = createExecutionContext();
    const waitUntil = vi.spyOn(context, "waitUntil");
    void callWorker(frameRequest(token, "203.0.113.62", frameId(7400)), { ...env, FRAMES: racing.bucket }, context);
    await until(() => racing.pending.length === 1);
    expect(waitUntil).toHaveBeenCalledTimes(1);

    await racing.pending[0].finish();
    await waitOnExecutionContext(context);

    expect(await env.FRAMES.head(`${hub}/aaaaaaaaaaaa/${frameId(7400)}.jpg`)).not.toBeNull();
    expect(await hubCount(hub)).toBe(1);
  });

  it("gives the frame back when the write is cut off, so the sender's retry stores it", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const racing = holdingPuts(env.FRAMES);
    const context = createExecutionContext();
    const cutOff = callWorker(frameRequest(token, "203.0.113.63", frameId(7500)), { ...env, FRAMES: racing.bucket }, context).catch(() => "failed");
    await until(() => racing.pending.length === 1);
    await racing.pending[0].finish(new Error("The operation was aborted"));
    expect(await cutOff).toBe("failed");
    await waitOnExecutionContext(context).catch(() => undefined);
    expect(await hubCount(hub)).toBe(0);

    expect((await upload(token, "203.0.113.63", frameId(7500))).status).toBe(201);
    expect(await env.FRAMES.head(`${hub}/aaaaaaaaaaaa/${frameId(7500)}.jpg`)).not.toBeNull();
    expect(await hubCount(hub)).toBe(1);
  });

  it("does not answer sent for a frame that was counted but never written", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const key = `${hub}/aaaaaaaaaaaa/${frameId(7600)}.jpg`;
    const counted = (await env.GATE.getByName("gate").reserve(hub, "unrelated-network", key, JPEG.byteLength)) as Reservation;

    const retried = await upload(token, "203.0.113.64", frameId(7600));

    expect(retried.status).toBe(429);
    expect(await code(retried)).toBe("rate_limited");
    expect(await env.FRAMES.head(key)).toBeNull();
    await env.GATE.getByName("gate").release(hub, "unrelated-network", key, counted);
  });

  it("leaves an object that is already in the bucket as it is and counts the send, so resending it cannot write to the bucket for free", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const hub = token.split(".")[0];
    const key = `${hub}/aaaaaaaaaaaa/${frameId(7100)}.jpg`;
    await env.FRAMES.put(key, new Uint8Array([...JPEG, 1]), { customMetadata: { label: "failure" } });
    const before = await gateState();

    const response = await upload(token, "203.0.113.61", frameId(7100), JPEG, { label: "good" });

    expect(response.status).toBe(201);
    expect((await env.FRAMES.head(key))!.customMetadata).toEqual({ label: "failure" });
    expect(await hubCount(hub)).toBe(1);
    expect((await gateState()).stored).toBe(before.stored);
  });
});

describe("a day boundary", () => {
  afterEach(() => vi.useRealTimers());

  it("takes a reservation back from the day it was made on, not the new one", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-03-01T23:59:59.900Z"));
    const gate = env.GATE.getByName("midnight");
    const reservation = (await gate.reserve("hub", "network", "frame", 10)) as Reservation;
    vi.setSystemTime(new Date("2030-03-02T00:00:00.100Z"));

    await gate.release("hub", "network", "frame", reservation);
    await runInDurableObject(gate, (_gate, state) => {
      const days = state.storage.sql.exec<{ day: string; scope: string; n: number }>("SELECT day, scope, n FROM counts WHERE scope = 'hub'").toArray();
      expect(days).toEqual([{ day: "2030-03-01", scope: "hub", n: 0 }]);
    });
    expect(await gate.storedBytes()).toBe(0);
  });
});

describe("a request that is refused", () => {
  const untouched = new Proxy(
    {},
    {
      get: (_target, property) => {
        throw new Error(`${String(property)} was reached`);
      },
    },
  );

  it("costs no gate or bucket call when the hub sends faster than the rate", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    const tooFast = { limit: async () => ({ success: false }) };
    const response = await callWorker(frameRequest(token, "203.0.113.70", frameId(7200)), { ...env, FRAME_RATE: tooFast, GATE: untouched, FRAMES: untouched } as unknown as typeof env);
    expect(response.status).toBe(429);
    expect(await code(response)).toBe("rate_limited");
    expect(Number(response.headers.get("Retry-After"))).toBeGreaterThan(0);
  });

  it("costs no gate call when a network registers faster than the rate", async () => {
    const tooFast = { limit: async () => ({ success: false }) };
    const response = await callWorker(
      new Request(`${ORIGIN}/register`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }),
      { ...env, REGISTER_RATE: tooFast, GATE: untouched } as unknown as typeof env,
    );
    expect(response.status).toBe(429);
    expect(await code(response)).toBe("rate_limited");
  });

  it("costs no bucket call when the hub is at its daily limit", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    for (let sent = 0; sent < UPLOADS_PER_HUB; sent += 1) await upload(token, "203.0.113.71", frameId(7300 + sent));
    const refused = await callWorker(frameRequest(token, "203.0.113.71", frameId(7399)), { ...env, FRAMES: untouched } as unknown as typeof env);
    expect(await code(refused)).toBe("hub_daily");
  });
});

describe("the gate", () => {
  it("stops one network at its daily limit however many hubs it uses", async () => {
    const gate = env.GATE.getByName("network-limit");
    for (let sent = 0; sent < UPLOADS_PER_NETWORK; sent += 1) expect(await gate.reserve(`hub-${sent}`, "198.51.100.1", `frame-${sent}`, 10)).toEqual(NEW);
    expect(await gate.reserve("another-hub", "198.51.100.1", "frame", 10)).toMatchObject({ status: 429, code: "network_daily" });
    expect(await gate.reserve("another-hub", "198.51.100.2", "frame", 10)).toEqual(NEW);
  });

  it("stops everyone at the global daily limit", async () => {
    const gate = env.GATE.getByName("global-limit");
    const taken = await Promise.all(
      Array.from({ length: UPLOADS_PER_DAY }, (_, sent) => gate.reserve(`hub-${sent}`, `network-${sent}`, `frame-${sent}`, 10)),
    );
    expect(taken).toEqual(taken.map(() => NEW));
    expect(await gate.reserve("late-hub", "late-network", "frame", 10)).toMatchObject({ status: 429, code: "global_daily" });
  });

  it("counts one frame once when two requests for it both find the bucket empty", async () => {
    const gate = env.GATE.getByName("same-frame");
    expect(await gate.reserve("hub", "network", "frame", 10)).toEqual(NEW);
    expect(await gate.reserve("hub", "network", "frame", 10)).toEqual({ ...NEW, bytes: 0, uploads: 0 });
    expect(await gate.storedBytes()).toBe(10);
    expect(await gate.reserve("hub", "network", "frame", 12)).toEqual({ ...NEW, bytes: 0, uploads: 0 });
    expect(await gate.storedBytes()).toBe(10);

    await gate.release("hub", "network", "other", (await gate.reserve("hub", "network", "other", 30)) as Reservation);
    expect(await gate.storedBytes()).toBe(10);
    expect(await gate.reserve("hub", "network", "other", 30)).toEqual({ ...NEW, bytes: 30 });
  });

  it("never lets the stored bytes pass the cap, and frees room when a write is released or the bucket is recounted", async () => {
    const gate = env.GATE.getByName("storage-cap");
    await gate.recount(STORED_BYTES_MAX - 100);
    const filling = (await gate.reserve("hub", "network", "first", 100)) as Reservation;
    expect(await gate.storedBytes()).toBe(STORED_BYTES_MAX);
    expect(await gate.reserve("hub", "network", "second", 1)).toEqual({ status: 507, code: "storage_full" });

    await gate.release("hub", "network", "first", filling);
    expect(await gate.reserve("hub", "network", "first", 100)).toEqual({ ...NEW, bytes: 100 });
    await gate.recount(0);
    expect(await gate.reserve("hub", "network", "third", FRAME_BYTES_MAX)).toEqual({ ...NEW, bytes: FRAME_BYTES_MAX });
  });

  it("keeps what a recount found when a frame reserved before it began is released", async () => {
    const duringTheListing = env.GATE.getByName("released-during-recount");
    const early = (await duringTheListing.reserve("hub", "network", "early", 100)) as Reservation;
    await duringTheListing.beginRecount(0);
    const late = (await duringTheListing.reserve("hub", "network", "late", 30)) as Reservation;
    await duringTheListing.release("hub", "network", "early", early);
    await duringTheListing.release("hub", "network", "late", late);
    await duringTheListing.recount(500);
    expect(await duringTheListing.storedBytes()).toBe(500);

    const afterTheListing = env.GATE.getByName("released-after-recount");
    const slow = (await afterTheListing.reserve("hub", "network", "slow", 100)) as Reservation;
    await afterTheListing.beginRecount(0);
    await afterTheListing.recount(500);
    await afterTheListing.release("hub", "network", "slow", slow);
    expect(await afterTheListing.storedBytes()).toBe(500);
    expect(await afterTheListing.reserve("hub", "network", "slow", 100)).toMatchObject({ bytes: 100, uploads: 1 });
  });
});

describe("rolling R2 limits", () => {
  const bindingsFor = (gate: ReturnType<typeof env.GATE.getByName>, bucket: R2Bucket) =>
    ({ ...env, GATE: { getByName: () => gate }, FRAMES: bucket }) as unknown as Env;

  const withLastOperation = async (name: string, kind: keyof typeof R2_OPERATIONS_MAX) => {
    const gate = env.GATE.getByName(name);
    const day = Math.floor(Date.now() / DAY_MS);
    await runInDurableObject(gate, (_gate, state) => {
      state.storage.kv.put(`r2_${kind}`, new Map([[day - R2_WINDOW_DAYS + 1, R2_OPERATIONS_MAX[kind] - 1]]));
    });
    return gate;
  };

  afterEach(() => vi.useRealTimers());

  it("counts failed writes and frees the oldest day's allowance at midnight", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-31T23:59:59Z"));
    const gate = await withLastOperation("rolling", "A");
    const reserved = (await gate.reserve("hub", "network", "frame", 10)) as Reservation;
    await gate.release("hub", "network", "frame", reserved);
    expect(await gate.reserve("hub", "network", "frame", 10)).toEqual({
      code: "global_daily", status: 429, retryAt: Date.UTC(2030, 1, 1) / 1000,
    });
    vi.setSystemTime(new Date("2030-02-01T00:00:00Z"));
    expect(await gate.reserve("hub", "network", "frame", 10)).toMatchObject({ uploads: 1 });
  });

  it("shares the last Class A operation between uploads and scheduled lists", async () => {
    const gate = await withLastOperation("shared", "A");
    const listing = countingCalls(env.FRAMES, "list");
    const bindings = bindingsFor(gate, listing.bucket);
    const tick = () => worker.scheduled(createScheduledController({ scheduledTime: Date.UTC(2030, 1, 1, 3) }), bindings);
    await tick();
    await tick();
    expect(listing.calls).toHaveLength(1);
    expect(await gate.reserve("hub", "network", "frame", 10)).toMatchObject({ code: "global_daily" });
  });

  it("allows one concurrent duplicate check against the last Class B operation and still accepts a new frame", async () => {
    const gate = await withLastOperation("duplicates", "B");
    const heads = countingCalls(env.FRAMES, "head");
    const bindings = bindingsFor(gate, heads.bucket);
    const token = await issueToken(env.TOKEN_SECRET);
    const send = (id: number) => callWorker(frameRequest(token, "203.0.113.81", frameId(id)), bindings);
    expect((await send(1)).status).toBe(201);
    const results = await Promise.all([send(1), send(1)]);
    expect(results.map((response) => response.status).sort()).toEqual([201, 429]);
    expect(heads.calls).toHaveLength(1);
    expect((await send(2)).status).toBe(201);
  });
});

describe("an inbox that has been pulled", () => {
  const forgetLastRecount = () => runInDurableObject(env.GATE.getByName("gate"), (_gate, state) => state.storage.kv.delete("recount_began_at"));
  const believeFull = () => env.GATE.getByName("gate").recount(STORED_BYTES_MAX);
  const bytesInBucket = async () => (await env.FRAMES.list()).objects.reduce((bytes, object) => bytes + object.size, 0);

  afterEach(async () => {
    const gate = env.GATE.getByName("gate");
    await gate.beginRecount(0);
    await gate.recount(await bytesInBucket());
  });

  it("takes frames again once a recount finds the room, without waiting for the night", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    await forgetLastRecount();
    await believeFull();
    const listing = countingCalls(env.FRAMES, "list");

    const response = await callWorker(frameRequest(token, "203.0.113.30", frameId(9000)), { ...env, FRAMES: listing.bucket });

    expect(response.status).toBe(201);
    expect(listing.calls.length).toBeGreaterThan(0);
    expect((await gateState()).stored).toBe(await bytesInBucket());
  });

  it("recounts at most once an hour, so a full inbox does not list the bucket on every frame", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    await forgetLastRecount();
    await believeFull();
    const fullBucket = new Proxy(env.FRAMES, {
      get(target, property) {
        const value = Reflect.get(target, property);
        if (property !== "list") return typeof value === "function" ? value.bind(target) : value;
        return async () => ({ objects: [{ size: STORED_BYTES_MAX, uploaded: new Date() }], truncated: false });
      },
    });
    const listing = countingCalls(fullBucket, "list");
    const full = { ...env, FRAMES: listing.bucket };

    for (let attempt = 0; attempt < 3; attempt += 1) {
      const refused = await callWorker(frameRequest(token, "203.0.113.31", frameId(9100 + attempt)), full);
      expect([refused.status, await code(refused)]).toEqual([507, "storage_full"]);
    }
    expect(listing.calls).toHaveLength(1);
  });
});

describe("the daily recount", () => {
  const at = (minute: number) => createScheduledController({ scheduledTime: Date.UTC(2026, 9, 7, 3, minute) });

  it("resets the stored total to what is really in the bucket", async () => {
    const token = await issueToken(env.TOKEN_SECRET);
    await upload(token, "203.0.113.20", frameId(5000));
    const before = await env.GATE.getByName("gate").storedBytes();
    await env.FRAMES.delete(`${token.split(".")[0]}/aaaaaaaaaaaa/${frameId(5000)}.jpg`);

    await worker.scheduled(at(0), env);

    const inBucket = (await env.FRAMES.list()).objects.reduce((bytes, object) => bytes + object.size, 0);
    expect(await env.GATE.getByName("gate").storedBytes()).toBe(inBucket);
    expect(inBucket).toBe(before - JPEG.byteLength);
  });

  it("clears yesterday's counts before it lists the bucket, so a run cut short still did that", async () => {
    const gate = env.GATE.getByName("gate");
    await runInDurableObject(gate, (_gate, state) =>
      state.storage.sql.exec("INSERT INTO counts (day, scope, key, n) VALUES ('2000-01-01', 'hub', 'old-hub', 5)").toArray(),
    );
    const cutShort = new Proxy(env.FRAMES, {
      get(target, property) {
        const value = Reflect.get(target, property);
        if (property !== "list") return typeof value === "function" ? value.bind(target) : value;
        return async () => {
          throw new Error("cut off");
        };
      },
    });

    await expect(worker.scheduled(at(0), { ...env, FRAMES: cutShort })).rejects.toThrow("cut off");

    expect((await gateState()).rows.filter(({ key }) => key === "old-hub")).toEqual([]);
  });

  it("picks the listing up where a run that was cut off left it, and leaves the stored total alone until it finishes", async () => {
    const gate = env.GATE.getByName("gate");
    for (const name of ["a", "b", "c"]) await env.FRAMES.put(`interrupted/${name}.jpg`, JPEG);
    const inBucket = (await env.FRAMES.list()).objects;
    await gate.recount(STORED_BYTES_MAX);
    const onePerPage = (pagesBeforeTheCut: number) => {
      const cursors: (string | undefined)[] = [];
      const bucket = new Proxy(env.FRAMES, {
        get(target, property) {
          const value = Reflect.get(target, property);
          if (property !== "list") return typeof value === "function" ? value.bind(target) : value;
          return async (options: R2ListOptions) => {
            if (cursors.length === pagesBeforeTheCut) throw new Error("cut off");
            cursors.push(options.cursor);
            return target.list({ ...options, limit: 1 });
          };
        },
      });
      return { bucket, cursors };
    };

    const cut = onePerPage(2);
    await expect(worker.scheduled(at(0), { ...env, FRAMES: cut.bucket })).rejects.toThrow("cut off");
    expect(await gate.storedBytes()).toBe(STORED_BYTES_MAX);

    const resumed = onePerPage(Infinity);
    for (let minute = 5; (await gate.storedBytes()) === STORED_BYTES_MAX; minute += 5) {
      await worker.scheduled(at(minute), { ...env, FRAMES: resumed.bucket });
    }
    expect(resumed.cursors[0]).toBeDefined();
    expect(cut.cursors.length + resumed.cursors.length).toBe(inBucket.length);
    expect(await gate.storedBytes()).toBe(inBucket.reduce((bytes, object) => bytes + object.size, 0));

    const afterwards = countingCalls(env.FRAMES, "list");
    await worker.scheduled(at(55), { ...env, FRAMES: afterwards.bucket });
    expect(afterwards.calls).toEqual([]);
  });

  it("keeps the bytes that arrive while the bucket is being listed", async () => {
    const gate = env.GATE.getByName("recount-race");
    await gate.reserve("hub", "network", "before", 300);
    await gate.beginRecount(0);
    await gate.reserve("hub", "network", "during", 50);
    await gate.recount(300);
    expect(await gate.storedBytes()).toBe(350);

    await gate.beginRecount(0);
    await gate.recount(350);
    expect(await gate.storedBytes()).toBe(350);
  });

  it("counts a frame as expiring once it is within the warning of the expiry", () => {
    const now = Date.UTC(2026, 9, 31);
    const uploadedDaysAgo = (days: number) => new Date(now - days * DAY_MS);
    expect(expiresSoon(uploadedDaysAgo(EXPIRY_DAYS - EXPIRY_WARN_DAYS), now)).toBe(true);
    expect(expiresSoon(uploadedDaysAgo(EXPIRY_DAYS - EXPIRY_WARN_DAYS - 1), now)).toBe(false);
    expect(expiresSoon(uploadedDaysAgo(EXPIRY_DAYS), now)).toBe(true);
  });

  it("reminds me when frames are close to expiring or the inbox is nearly full", () => {
    expect(reminders({ bytes: 1024, expiring: 0 })).toEqual([]);
    expect(reminders({ bytes: 1024, expiring: 312 })).toEqual(["312 frames expire within 7 days."]);
    expect(reminders({ bytes: STORED_BYTES_WARN, expiring: 0 })).toEqual(["The inbox is 80% full."]);
  });
});
