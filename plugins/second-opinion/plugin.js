// The key belongs to the plugin, so all monitors using it share one destination.
// Editing the address revokes approval before another picture or key can go out.
plugin.action((name, arg, ctx) => {
  const value = arg.trim();
  if (name === "endpoint" && value !== ctx.store.endpoint) {
    ctx.store.endpoint = /^https?:\/\/[^/?#@{}\s]+\/(?:[^?#{}\s]+\/)?chat\/completions$/.test(value) ? value : "";
    ctx.store.authentication = "";
  }
  if (name === "model") ctx.store.model = value;
  if (name === "authentication") ctx.store.authentication = value;
});

plugin.render((ctx) => {
  if (!ctx.target) return null;
  const { endpoint, model, authentication } = ctx.store;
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
      { type: "input", label: "Chat Completions URL", value: endpoint, action: "endpoint", placeholder: "http://localhost:11434/v1/chat/completions" },
      !endpoint && { type: "text", value: "Enter the full URL ending in /chat/completions. Leave out passwords and query strings." },
      { type: "input", label: "Vision model", value: model, action: "model" },
      !!endpoint && { type: "select", label: "Authentication", value: authentication, action: "authentication", options },
      !!endpoint && { type: "text", muted: true, value: secure
        ? "Save your API key in Settings, Plugins, Second opinion."
        : "HTTP sends pictures unencrypted. Only use it on a trusted network. API keys require HTTPS." },
      (!model || !authentication) && { type: "text", value: "Checks are off until you enter a model and choose how to connect." },
    ],
  };
});
