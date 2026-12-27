// The key belongs to the plugin, so all monitors using it share one destination.
// Editing the address revokes approval before another picture or key can go out.
plugin.action((name, arg, ctx) => {
  const value = arg.trim();
  if (name === "api" && value !== (ctx.store.api || "chat")) {
    ctx.store.api = value;
    ctx.store.endpoint = value === "decisions" ? "https://openrouter.ai/api/v1/decisions" : "";
    ctx.store.model = value === "decisions" ? "google/gemini-decision-2" : "";
    ctx.store.authentication = "";
  }
  if (name === "endpoint" && value !== ctx.store.endpoint) {
    const suffix = ctx.store.api === "decisions" ? "/decisions" : "/chat/completions";
    ctx.store.endpoint = value.endsWith(suffix) && /^https?:\/\/[^/?#@{}\s]+\/[^?#{}\s]+$/.test(value) ? value : "";
    ctx.store.authentication = "";
  }
  if (name === "model") ctx.store.model = value;
  if (name === "authentication") ctx.store.authentication = value;
});

plugin.render((ctx) => {
  if (!ctx.target) return null;
  const { endpoint, model, authentication } = ctx.store;
  const decisions = ctx.store.api === "decisions";
  const secure = endpoint?.startsWith("https://");
  const options = [
    { value: "", label: "Choose how to connect" },
    { value: "none", label: "No API key" },
  ];
  if (secure) options.push({ value: endpoint, label: "Send my saved API key" });
  return {
    type: "col",
    children: [
      { type: "text", value: "All monitors using Second opinion share these settings. The endpoint receives up to two camera pictures, a layer preview when available and any context you choose." },
      { type: "select", label: "Model type", value: ctx.store.api || "chat", action: "api", options: [
        { value: "chat", label: "Vision language model (Chat Completions)" },
        { value: "decisions", label: "Vision decision model (Decisions API)" },
      ] },
      { type: "input", label: decisions ? "Decisions URL" : "Chat Completions URL", value: endpoint, action: "endpoint",
        placeholder: decisions ? "https://openrouter.ai/api/v1/decisions" : "http://localhost:11434/v1/chat/completions" },
      !endpoint && { type: "text", value: "Enter the full URL ending in " + (decisions ? "/decisions" : "/chat/completions") + ". Leave out passwords and query strings." },
      decisions && { type: "text", value: "Decision models score a fixed list of answers. The OpenRouter preset sends pictures to a paid cloud service when connected." },
      { type: "input", label: "Vision model", value: model, action: "model" },
      !!endpoint && { type: "select", label: "Authentication", value: authentication, action: "authentication", options },
      !!endpoint && { type: "text", muted: true, value: secure
        ? "Save your API key in Settings, Plugins, Second opinion."
        : "HTTP sends pictures unencrypted. Only use it on a trusted network. API keys require HTTPS." },
      (!model || !authentication) && { type: "text", value: "Checks are off until you enter a model and choose how to connect." },
    ],
  };
});
