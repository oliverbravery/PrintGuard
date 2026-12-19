# Second opinion

I use this plugin to check a possible print failure and see what might have gone wrong. You can ask for a suspected cause without letting a model silence your phone.

## Set it up

1. Install and enable Second opinion in Settings → Plugins. Save a key on the plugin page if your endpoint needs one.
2. Open a monitor and go to Configure → Second opinion. Pick a model type from the table below. All monitors using this plugin share one connection.
3. Check the URL and model, then choose No API key or Send my saved API key. Keys require HTTPS. Changing the model type or URL clears this choice.
4. In Notification checks, select Second opinion as the verifier. Choose what it does on this monitor. Choose Off to stop sending pictures.

| Model type | Example URL | Model |
|---|---|---|
| Vision language model, [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | `http://localhost:11434/v1/chat/completions` for [Ollama](https://docs.ollama.com/api/openai-compatibility), or `https://api.openai.com/v1/chat/completions` | The name of a vision model your server accepts |
| Vision decision model, [Decisions API](https://openrouter.ai/docs/guides/features/decisions) | `https://openrouter.ai/api/v1/decisions` | [google/gemini-decision-2](https://openrouter.ai/google/gemini-decision-2) or another image model supporting choice questions |

In Docker, `localhost` is the container itself. Use an address the hub can reach.

![Choosing a model type and what to check](shots/settings.png)

## What gets checked

- **Verify notifications** lets a dismissal skip an alert-only push. Choose Alert in Tune and turn on Push notifications. Errors, uncertain replies and timeouts let the push through. A model can dismiss a real failure, so check your history.
- **Identify failures** adds a suspected cause and a short description to History, MQTT and alert-only pushes. You can use this with push off or after a pause or cancellation. Printer actions and their notifications go ahead immediately.

I send one request per check, even with both switches on. A language model replies with a single label. A decision model scores a fixed list of answers. I require at least 85% for a dismissal and 80% for a failure. These scores are estimates. Changing the set of labels can change the answer. PrintGuard supplies a fixed description for each suspected cause. Unknown means it couldn't give you a specific one.

## What leaves the hub

The service receives the triggering picture, a newer picture if available and a preview of the expected print when PrintGuard can match the current layer. A layer plugin's image replaces the preview and its note goes with the pictures. Second opinion doesn't request raw G-code.

HTTP sends pictures unencrypted. Use it only on a network you trust. A cloud provider may charge for each check and keep a copy of the pictures. The hub gives the endpoint ten seconds to answer, so a local model that spends longer loading will miss the check.
