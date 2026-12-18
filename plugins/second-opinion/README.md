# Second opinion

I use this plugin to get a second opinion on a possible print failure before my phone goes off. It works with a vision model that accepts pictures through the [OpenAI Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create), including [Ollama](https://docs.ollama.com/api/openai-compatibility) on your own network.

A model can miss a real failure. Only a clear `dismissed` reply skips a push notification. If the model is unsure, the reply is incomplete or the request times out, PrintGuard sends the alert as usual. You can still see dismissed alerts in the monitor's history. Automatic pauses, cancellations and separate alert plugins work as before.

## Set it up

1. Install and enable Second opinion in Settings → Plugins. If your endpoint needs a key, save it on the plugin page.
2. Open a monitor and choose Alert in Tune. In Configure, switch on Push notifications.
3. Under Second opinion, enter the full Chat Completions URL and the vision model name your server accepts. For example, use `http://localhost:11434/v1/chat/completions` for Ollama on the hub's machine, or `https://api.openai.com/v1/chat/completions` for OpenAI. In Docker, `localhost` is the container itself. Use an address the hub can reach.
4. Choose No API key or Send my saved API key. Keys require HTTPS. Changing the URL clears this choice.
5. Under Notification checks, choose Second opinion as the verifier for each monitor you want checked. Choose Off to stop checking that monitor.

![Choosing Second opinion and connecting it to a local vision model](shots/settings.png)

## What leaves the hub

All monitors using this plugin share one endpoint, model and key. The service receives the picture that triggered the alert, a newer picture if available and a preview of the expected print when PrintGuard can match the current layer. If you choose a layer context plugin, its image replaces the preview and its note goes with the pictures. The worker doesn't request raw G-code.

HTTP sends the pictures unencrypted. Use it only on a network you trust. A cloud provider may charge for each check and keep a copy of the pictures. The hub gives the endpoint ten seconds to answer, so a local model that spends longer loading will miss the check.
