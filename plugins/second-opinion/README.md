# Second opinion

Second opinion lets you use a vision model to check for false alarms or work out what's gone wrong with a print. You can run one locally with [Ollama](https://docs.ollama.com/api/openai-compatibility) or use a service such as [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) or [OpenRouter](https://openrouter.ai/docs/guides/features/decisions).

## Verify alerts

If **PrintGuard** mistakes your supports for spaghetti, the model can dismiss the alert. Your print carries on and you won't get a notification. You can still see the alert in History.

By default, PrintGuard waits up to 20 seconds for an answer before pausing or cancelling a print or sending a notification. If the model's unsure or the check fails or times out, PrintGuard goes ahead as usual.

## Identify failures

The model can also spot problems such as warping or a print coming loose from the bed. PrintGuard saves the suspected cause in History and publishes it over MQTT.

You can use both options together, but a second model can miss a real failure too. With just Identify failures on, PrintGuard won't wait for the model before pausing or cancelling a print.

## Set it up

1. Install and enable Second opinion under Plugins in Settings. Save your API key there if you need one.
2. Open your monitor's Configure tab and scroll down to Second opinion.
3. For Ollama or OpenAI, choose Vision language model and enter the Chat Completions URL and model name. Choosing Vision decision model fills these in for OpenRouter.
4. Choose No API key or Send my saved API key. API keys require HTTPS.
5. Under Alert checks, set Verifier to Second opinion. Verify alerts is on by default.

All monitors share the same connection. To stop checks on one monitor, set its Verifier to Off.

## What gets sent

Each check sends up to two camera frames and a preview of the current layer if available. A layer context plugin can replace the preview and add a note. Identify failures sends pictures even with notifications off.

HTTP sends pictures unencrypted. A cloud provider may store them and charge you per check.

![Second opinion using Ollama with both checks enabled](shots/settings.png)
