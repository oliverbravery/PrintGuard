import { z } from "zod";
import { Gate, type Refusal } from "./gate";
import {
  BUNDLE_BYTES_MAX,
  CONTEXT_BYTES_MAX,
  CONTEXT_MAX,
  DAY_MS,
  EXPIRY_DAYS,
  EXPIRY_WARN_DAYS,
  FRAME_BYTES_MAX,
  RATE_PERIOD_S,
  RECOUNT_GAP_MS,
  RECOUNT_PAGES_PER_RUN,
  STORED_BYTES_MAX,
  STORED_BYTES_WARN,
  TRACE_BYTES_MAX,
} from "./limits";
import { isJpeg } from "./jpeg";
import { hubOf, issueToken, keyed } from "./token";

export { Gate };

const frameId = z.string().regex(/^[0-9a-f]{12}$/);
const label = (maxLength: number) =>
  z.string().max(maxLength).regex(/^\P{Cc}*$/u).refine((value) => !/=\?.*\?=/s.test(value));

const common = {
  print: frameId,
  frame: frameId,
  ts: z.number(),
  version: label(20),
  provider: label(40),
  printer: label(80),
};

const BedPhoto = z.strictObject({
  ...common,
  kind: z.literal("bed"),
  bed_state: z.enum(["clear", "occupied", "debris", "purge_only", "plate_missing", "unclear"]),
  capture_stage: z.enum(["before", "preparing", "finished", "recording", "manual"]),
});

const PrintFrame = z.object({
  ...common,
  label: z.enum(["good", "failure"]),
  kind: z.enum(["alert", "streak", "spike", "near", "spaced", "added"]),
  score: z.number().min(0).max(1),
  threshold: z.number().min(0).max(1),
  model: label(20).optional(),
  runtime: label(20).optional(),
  tiled: z.boolean().optional(),
  streak: z.number().int().min(0).optional(),
  status: z.enum(["printing", "preparing", "paused", "idle", "error", "offline", "unknown"]).optional(),
  progress: z.number().min(0).max(100).optional(),
  standard_vote: z.boolean().optional(),
  consecutive: z.number().int().min(1).max(30).optional(),
  cooldown_s: z.number().int().min(0).max(600).optional(),
  on_defect: z.enum(["none", "pause", "cancel"]).optional(),
  outcome: z.enum(["finished", "cancelled", "error"]).optional(),
  alert: frameId.optional(),
  action: z.enum(["none", "pause", "cancel", "failed"]).optional(),
  resumed: z.boolean().optional(),
  context_offsets: z.array(z.number().positive().max(120)).min(1).max(CONTEXT_MAX).optional(),
});

const FrameDetails = z.discriminatedUnion("kind", [PrintFrame, BedPhoto]);

const BUNDLE_TYPE = /^multipart\/form-data; boundary=[0-9A-Za-z_-]{1,70}$/;
const BAD_BUNDLE: Refusal = { status: 400, code: "bad_bundle" };
const NOT_JPEG: Refusal = { status: 415, code: "not_jpeg" };
const TOO_LARGE: Refusal = { status: 413, code: "too_large" };

const isGzip = (bytes: Uint8Array) => bytes.byteLength >= 20 && bytes[0] === 0x1f && bytes[1] === 0x8b && bytes[2] === 0x08;

const refuse = ({ status, code, retryAt }: Refusal) =>
  Response.json(
    { code, retry_at: retryAt },
    { status, headers: retryAt ? { "Retry-After": String(Math.max(1, Math.ceil(retryAt - Date.now() / 1000))) } : {} },
  );

export function networkOf(address: string): string {
  if (!address.includes(":")) return address;
  const [head, tail = ""] = address.split("::");
  const leading = head.split(":").filter(Boolean);
  const trailing = tail.split(":").filter(Boolean);
  const groups = [...leading, ...Array<string>(8 - leading.length - trailing.length).fill("0"), ...trailing];
  return groups.slice(0, 3).map((group) => parseInt(group, 16).toString(16)).join(":");
}

const callerNetwork = (request: Request, env: Env) =>
  keyed(networkOf(request.headers.get("CF-Connecting-IP") ?? "unknown"), env.TOKEN_SECRET);

const parseDetails = (header: string | null) => {
  try {
    return FrameDetails.safeParse(JSON.parse(header ?? ""));
  } catch {
    return FrameDetails.safeParse(null);
  }
};

const sentByABrowser = (request: Request) =>
  request.headers.has("Origin") || request.headers.get("Content-Type") !== "application/json";

const tooFast = (): Refusal => ({ status: 429, code: "rate_limited", retryAt: Math.ceil(Date.now() / 1000) + RATE_PERIOD_S });

async function register(request: Request, env: Env): Promise<Response> {
  if (sentByABrowser(request)) return refuse({ status: 403, code: "browser" });
  const network = await callerNetwork(request, env);
  if (!(await env.REGISTER_RATE.limit({ key: network })).success) return refuse(tooFast());
  const refusal = await env.GATE.getByName("gate").register(network);
  if (refusal) return refuse(refusal);
  return Response.json({ token: await issueToken(env.TOKEN_SECRET) }, { status: 201 });
}

async function storeFrame(request: Request, env: Env, context: ExecutionContext): Promise<Response> {
  const hub = await hubOf((request.headers.get("Authorization") ?? "").replace(/^Bearer /, ""), env.TOKEN_SECRET);
  if (!hub) return refuse({ status: 401, code: "token" });
  if (!(await env.FRAME_RATE.limit({ key: hub })).success) return refuse(tooFast());
  const contentType = request.headers.get("Content-Type") ?? "";
  const bundled = BUNDLE_TYPE.test(contentType);
  const bytesMax = bundled ? BUNDLE_BYTES_MAX : FRAME_BYTES_MAX;
  const declaredBytes = Number(request.headers.get("Content-Length"));
  if (!(declaredBytes > 0)) return refuse({ status: 411, code: "length" });
  if (declaredBytes > bytesMax) return refuse(TOO_LARGE);
  const details = parseDetails(request.headers.get("X-Frame"));
  if (!details.success) return refuse({ status: 400, code: "details" });
  const body = new Uint8Array(await request.arrayBuffer());
  if (body.byteLength > bytesMax) return refuse(TOO_LARGE);
  if (details.data.kind === "bed" && bundled) return refuse(BAD_BUNDLE);
  const contexts = details.data.kind === "bed" ? 0 : details.data.context_offsets?.length ?? 0;
  const refusal = bundled ? await bundleRefusal(body, contentType, contexts) : contexts ? BAD_BUNDLE : isJpeg(body) ? null : NOT_JPEG;
  if (refusal) return refuse(refusal);

  const { print, frame, ...labels } = details.data;
  const key = `${hub}/${print}/${frame}.jpg`;
  const stored = reserveAndWrite(env, hub, await callerNetwork(request, env), key, body, bundled ? contentType : "image/jpeg", labels);
  context.waitUntil(stored);
  return stored;
}

async function bundleRefusal(body: Uint8Array, contentType: string, contexts: number): Promise<Refusal | null> {
  let form: FormData;
  try {
    form = await new Response(body, { headers: { "Content-Type": contentType } }).formData();
  } catch {
    return BAD_BUNDLE;
  }
  const parts: [(File | string)[], number, (bytes: Uint8Array) => boolean, Refusal][] = [
    [form.getAll("frame"), FRAME_BYTES_MAX, isJpeg, NOT_JPEG],
    [form.getAll("context"), CONTEXT_BYTES_MAX, isJpeg, NOT_JPEG],
    [form.getAll("trace"), TRACE_BYTES_MAX, isGzip, BAD_BUNDLE],
  ];
  const [frames, context, traces] = parts.map(([values]) => values.length);
  if (frames !== 1 || context !== contexts || traces > 1 || [...form.keys()].length !== frames + context + traces) return BAD_BUNDLE;
  for (const [values, bytesMax, valid, invalid] of parts) {
    for (const value of values) {
      if (typeof value === "string") return BAD_BUNDLE;
      if (value.size > bytesMax) return TOO_LARGE;
      if (!valid(new Uint8Array(await value.arrayBuffer()))) return invalid;
    }
  }
  return null;
}

async function reserveAndWrite(
  env: Env,
  hub: string,
  network: string,
  key: string,
  body: Uint8Array,
  contentType: string,
  labels: Record<string, unknown>,
): Promise<Response> {
  const gate = env.GATE.getByName("gate");
  let reserved = await gate.reserve(hub, network, key, body.byteLength);
  if ("code" in reserved && reserved.code === "storage_full" && (await recountBucket(env, RECOUNT_GAP_MS))) {
    reserved = await gate.reserve(hub, network, key, body.byteLength);
  }
  if ("code" in reserved) return refuse(reserved);
  if (reserved.uploads === 0) return (await env.FRAMES.head(key)) ? Response.json({}, { status: 201 }) : refuse(tooFast());
  let written: R2Object | null;
  try {
    written = await env.FRAMES.put(key, body, {
      onlyIf: { etagDoesNotMatch: "*" },
      httpMetadata: { contentType },
      customMetadata: Object.fromEntries(Object.entries(labels).map(([name, value]) => [name, String(value)])),
    });
  } catch (error) {
    await gate.release(hub, network, key, reserved);
    throw error;
  }
  if (!written) await gate.release(hub, network, key, { ...reserved, uploads: 0 });
  return Response.json({}, { status: 201 });
}

export function reminders(inbox: { bytes: number; expiring: number }): string[] {
  const lines: string[] = [];
  if (inbox.expiring > 0) lines.push(`${inbox.expiring} frames expire within ${EXPIRY_WARN_DAYS} days.`);
  if (inbox.bytes >= STORED_BYTES_WARN) lines.push(`The inbox is ${Math.round((100 * inbox.bytes) / STORED_BYTES_MAX)}% full.`);
  return lines;
}

export const expiresSoon = (uploaded: Date, now: number) =>
  uploaded.getTime() <= now - (EXPIRY_DAYS - EXPIRY_WARN_DAYS) * DAY_MS;

async function recountBucket(env: Env, minimumGapMs: number): Promise<{ bytes: number; expiring: number } | null> {
  const gate = env.GATE.getByName("gate");
  const listing = await gate.resumeRecount(minimumGapMs);
  if (!listing) return null;
  const now = Date.now();
  for (let pages = 0; pages < RECOUNT_PAGES_PER_RUN; pages += 1) {
    if (!(await gate.takeOperation("A"))) return null;
    const page = await env.FRAMES.list({ cursor: listing.cursor });
    for (const object of page.objects) {
      listing.bytes += object.size;
      if (expiresSoon(object.uploaded, now)) listing.expiring += 1;
    }
    listing.cursor = page.truncated ? page.cursor : undefined;
    if (!listing.cursor) {
      await gate.recount(listing.bytes);
      return listing;
    }
    await gate.checkpointRecount(listing);
  }
  return null;
}

async function recountAndRemind(env: Env, scheduledTime: number): Promise<void> {
  const onTheHour = new Date(scheduledTime).getUTCMinutes() === 0;
  const inbox = await recountBucket(env, onTheHour ? 0 : Infinity);
  if (!inbox) return;
  const lines = reminders(inbox);
  if (lines.length === 0) return;
  await env.EMAIL.send({
    to: env.REMINDER_TO,
    from: env.REMINDER_FROM,
    subject: "PrintGuard feedback inbox needs pulling",
    text: [...lines, "Run the pull script."].join("\n"),
  });
}

export default {
  async fetch(request, env, context) {
    const { pathname } = new URL(request.url);
    if (env.ACCEPTING !== "true") return refuse({ status: 503, code: "closed" });
    if (request.method === "POST" && pathname === "/register") return register(request, env);
    if (request.method === "PUT" && pathname === "/frame") return storeFrame(request, env, context);
    return new Response(null, { status: 404 });
  },
  async scheduled(controller, env) {
    await recountAndRemind(env, controller.scheduledTime);
  },
} satisfies ExportedHandler<Env>;
