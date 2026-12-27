# Layer supports

Thin supports can look like spaghetti on camera. This example tells a plugin such as [Second opinion](../../../plugins/second-opinion) when your slicer has marked supports on the current layer.

1. Open Plugins in Settings. Install `oliverbravery/PrintGuard/docs/examples/layer-supports` from GitHub and enable it.
2. Open your monitor's Configure tab. Under Alert checks, choose a verifier that accepts print previews and set Layer context plugin to Layer supports.
3. Start a print from the PrintGuard library. PrintGuard needs to match the file to the running print and read the current layer from your printer.

The [worker](worker.js) looks for `;TYPE:Support` or `; FEATURE: Support` in that layer's G-code, including support interfaces. If it can't find either, the note gives just the layer number and total layer count.

The verifier gets the note and a preview if available. It can forward both to a service even though Layer supports has no network permission of its own.

See [Writing plugins](../../plugin-development.md) for the worker API.
