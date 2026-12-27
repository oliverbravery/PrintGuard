import { parse } from "acorn";
import { simple } from "acorn-walk";
import { parseFragment } from "parse5";
import type { Permission, PluginManifest } from "./types";
import { isLocalAddress, matches, reachesLocal, webUrl } from "./urls.ts";

export interface Finding {
  kind: "unused" | "undeclared" | "dynamic";
  what: string;
}

interface Call {
  permission: string | null;
  url: string | null;
  link: { kind: string; name: string } | null;
  dynamic: string | null;
}

interface Tables {
  commands: Record<string, string>;
  collections: Record<string, string>;
  events: Record<string, string>;
}

const CTX_PERMISSIONS: Record<string, string> = { notify: "notify", sound: "sound", background: "background" };
const PLUGIN_PERMISSIONS: Record<string, string> = { route: "routes", gate: "gate", serve: "link:provide", verify: "alert:verify", context: "print:context" };
const NETWORK_CALLS = ["http", "socket"];
const LINK_CALLS: Record<string, string> = { call: "link:consume", publish: "link:provide" };
const WITHHELD_SECRETS = ["oauth_refresh", "oauth_expires", "oauth_client_id"];
const CONTEXT_PARAMETER: Record<string, number> = { render: 0, action: 2, on: 1, route: 1, gate: 1, serve: 1, verify: 1, context: 1 };
const CONTEXT_FIELDS = ["state", "target", "surface", "assets", "store", "theme", "secrets"];
const GLOBAL_APIS = ["plugin", "pg"];
const RENAMED_API = "its API under another name";
const SECRET_REFERENCE = /\{\{\s*secret\.([a-z0-9_-]{1,40})\s*\}\}/g;

function literalField(argument: any, field: string): string | null {
  if (argument?.type !== "ObjectExpression") return null;
  const property = argument.properties.find((p: any) => p.key?.name === field || p.key?.value === field);
  if (!property) return null;
  if (property.value.type === "Literal" && typeof property.value.value === "string") return property.value.value;
  if (property.value.type === "TemplateLiteral" && property.value.expressions.length === 0) {
    return property.value.quasis[0].value.cooked;
  }
  return null;
}

function scriptsIn(html: string): string {
  const scripts: string[] = [];
  const walk = (node: any) => {
    if (node.nodeName === "script") scripts.push(node.childNodes?.[0]?.value ?? "");
    for (const child of node.childNodes ?? []) walk(child);
  };
  walk(parseFragment(html));
  return scripts.join("\n;\n");
}

function callsIn(code: string, tables: Tables, owners: string[]): { calls: Call[]; secrets: string[]; failed: string | null } {
  const calls: Call[] = [];
  const secrets: string[] = [];
  const apis = [...owners, "plugin"];
  const named: any[] = [];
  const members: any[] = [];
  const called = new Set<any>();
  const network = (request: any) => {
    const url = literalField(request, "url");
    calls.push({ permission: "net", url, link: null, dynamic: url ? null : "an address it builds as it runs" });
  };
  const uses = (permission: string) => calls.push({ permission, url: null, link: null, dynamic: null });
  let renamed = false;
  let tree: any;
  try {
    tree = parse(code, { ecmaVersion: "latest", allowReturnOutsideFunction: true });
  } catch (err) {
    return { calls, secrets, failed: err instanceof Error ? err.message : String(err) };
  }

  simple(tree, {
    Literal(node: any) {
      if (typeof node.value === "string") {
        for (const found of node.value.matchAll(SECRET_REFERENCE)) secrets.push(found[1]);
      }
    },
    TemplateElement(node: any) {
      for (const found of String(node.value.cooked ?? "").matchAll(SECRET_REFERENCE)) secrets.push(found[1]);
    },
    Identifier(node: any) {
      if (apis.includes(node.name) || node.name === "arguments") named.push(node);
    },
    MemberExpression(node: any) {
      if (!node.computed && apis.includes(node.object?.name)) members.push(node);
      if (GLOBAL_APIS.includes(node.computed ? node.property?.value : node.property?.name)) renamed = true;
      const inner = node.object;
      if (inner?.type === "MemberExpression" && owners.includes(inner.object?.name) && inner.property?.name === "state") {
        const prop = node.property?.name;
        const reads = prop && Object.hasOwn(tables.collections, prop) ? tables.collections[prop] : undefined;
        if (reads) calls.push({ permission: reads, url: null, link: null, dynamic: null });
      }
    },
    CallExpression(node: any) {
      const callee = node.callee;
      if (callee?.type !== "MemberExpression") return;
      called.add(callee);
      const owner = callee.object?.name;
      const method = callee.property?.name;
      if (owner === "plugin" && method && Object.hasOwn(CONTEXT_PARAMETER, method)) {
        const handler = node.arguments.at(-1);
        const inline = handler?.type === "ArrowFunctionExpression" || handler?.type === "FunctionExpression";
        const context = (parameter: any, at: number) => parameter.type === "Identifier" && (parameter.name === "ctx") === (at === CONTEXT_PARAMETER[method]);
        if (!inline || !handler.params.every(context)) renamed = true;
        if (inline && (method === "verify" || method === "context")) {
          simple(handler.body, {
            MemberExpression(member: any) {
              const name = member.computed ? member.property.value : member.property.name;
              if (name === "print" && member.object.name === handler.params[0]?.name) uses("print:preview");
              if (name === "gcode") uses("print:gcode");
            },
            Property(property: any) {
              if (method === "verify" && (property.key.name ?? property.key.value) === "http") network(property.value);
            },
          });
        }
      }
      if (owner === "plugin" && method && Object.hasOwn(PLUGIN_PERMISSIONS, method)) {
        uses(PLUGIN_PERMISSIONS[method]);
        if (method === "verify") uses("camera:frames");
        if (method === "context") uses("print:preview");
      }
      if (owner === "plugin" || owners.includes(owner)) {
        if (method === "on" && node.arguments?.[0]?.type === "Literal") {
          const eventName = String(node.arguments[0].value);
          const implied = Object.hasOwn(tables.events, eventName) ? tables.events[eventName] : undefined;
          if (implied) calls.push({ permission: implied, url: null, link: null, dynamic: null });
        }
      }
      if (!owners.includes(owner)) return;
      if (method && Object.hasOwn(CTX_PERMISSIONS, method)) uses(CTX_PERMISSIONS[method]);
      const argument = node.arguments[0];
      if (method === "command") {
        const named = literalField(argument, "cmd");
        const runs = named && Object.hasOwn(tables.commands, named) ? tables.commands[named] : null;
        calls.push({ permission: runs, url: null, link: null, dynamic: named ? null : "a command it builds as it runs" });
        if (named && !runs) calls.push({ permission: null, url: null, link: null, dynamic: `an unknown command, ${named}` });
      }
      if (method && Object.hasOwn(LINK_CALLS, method)) {
        const to = method === "call" ? literalField(argument, "to") : null;
        const channel = literalField(argument, "channel");
        const named = method === "call" ? (to && channel ? `${to}:${channel}` : null) : channel;
        calls.push({
          permission: LINK_CALLS[method],
          url: null,
          link: named ? { kind: method, name: named } : null,
          dynamic: named ? null : `a plugin channel it names as it runs`,
        });
      }
      if (NETWORK_CALLS.includes(method)) network(argument);
    },
  });
  const understood = new Set(
    members
      .filter((member) => called.has(member) || (member.object.name !== "plugin" && CONTEXT_FIELDS.includes(member.property.name)))
      .map((member) => member.object),
  );
  if (renamed || named.some((name) => !understood.has(name))) calls.push({ permission: null, url: null, link: null, dynamic: RENAMED_API });
  return { calls, secrets, failed: null };
}

export function lint(
  manifest: PluginManifest,
  sources: Record<string, string>,
  permissions: Permission[],
  eventPermissions: Record<string, string>,
): Finding[] {
  const tables: Tables = {
    commands: Object.fromEntries(
      permissions.flatMap((permission) => (permission.commands ?? []).map((command) => [command, permission.id])),
    ),
    collections: Object.fromEntries(
      permissions.flatMap((permission) => Object.keys(permission.fields ?? {}).map((collection) => [collection, permission.id])),
    ),
    events: eventPermissions,
  };
  const findings: Finding[] = [];
  const calls: Call[] = [];
  const secrets: string[] = [];

  for (const [name, code] of Object.entries(sources)) {
    const panel = name.endsWith(".html");
    const read = callsIn(panel ? scriptsIn(code) : code, tables, panel ? ["pg"] : ["ctx"]);
    if (read.failed) findings.push({ kind: "dynamic", what: `${name} could not be read, ${read.failed}` });
    calls.push(...read.calls);
    secrets.push(...read.secrets);
  }

  const wanted = new Set(calls.map((call) => call.permission).filter(Boolean) as string[]);
  const declared = new Set(manifest.permissions);
  if (manifest.consumes.length) wanted.add("link:consume");
  if (Object.keys(manifest.provides).length) wanted.add("link:provide");
  const local = manifest.urls.some(reachesLocal);
  const localSignIn = [manifest.oauth.authorize_url, manifest.oauth.token_url].some((url) => {
    const parsed = url ? webUrl(url) : null;
    return parsed !== null && isLocalAddress(new URL(parsed).hostname);
  });
  for (const event of manifest.events) {
    if (Object.hasOwn(tables.events, event)) wanted.add(tables.events[event]);
  }

  for (const permission of wanted) {
    if (!declared.has(permission)) findings.push({ kind: "undeclared", what: permission });
  }
  for (const permission of declared) {
    const implied = permission === "net:local" ? (wanted.has("net") && local) || localSignIn : permission === "oauth" || permission === "camera:view";
    if (!wanted.has(permission) && !implied) findings.push({ kind: "unused", what: permission });
  }
  for (const call of calls) {
    if (call.url && !manifest.urls.some((pattern) => matches(pattern, call.url as string))) {
      findings.push({ kind: "undeclared", what: call.url });
    }
  }
  for (const call of calls) {
    if (!call.link) continue;
    const declared = call.link.kind === "call" ? manifest.consumes.includes(call.link.name) : Object.hasOwn(manifest.provides, call.link.name);
    if (!declared) findings.push({ kind: "undeclared", what: call.link.name });
  }
  for (const name of new Set(secrets)) {
    if ((!Object.hasOwn(manifest.secrets, name) && name !== "oauth") || WITHHELD_SECRETS.includes(name)) findings.push({ kind: "undeclared", what: `{{secret.${name}}}` });
  }
  for (const what of new Set(calls.map((call) => call.dynamic).filter(Boolean) as string[])) {
    findings.push({ kind: "dynamic", what });
  }
  return findings;
}
