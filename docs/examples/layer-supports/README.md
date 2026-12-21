# Layer supports

I use this example to tell a verifier when the slicer has marked supports on the current layer. A camera can make thin supports look like loose strands of filament.

1. In Settings -> Plugins, install `oliverbravery/PrintGuard/docs/examples/layer-supports` and enable it.
2. In the monitor's Configure tab, choose a verifier that accepts print previews, then select Layer supports under Layer context plugin.
3. Start a supported print from the PrintGuard library. The hub needs to match the running job and read the current layer from the printer.

The worker looks for `;TYPE:Support` or `; FEATURE: Support` comments, including support interfaces. It returns the preview, the layer number and a short note. If the slicer leaves out those comments or the raw layer isn't available, the note gives just the layer number.

The example has no network permission. Your verifier can still forward the note and preview to its own service. See [Writing plugins](../../plugin-development.md) for the worker API.
