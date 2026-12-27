// Cura and PrusaSlicer use TYPE. Bambu Studio and OrcaSlicer also use FEATURE.
// Missing labels tell us nothing about whether the print needs supports.
plugin.context((request) => {
  if (!request.print) return {};
  const { layer, layers, preview } = request.print;
  const support = /^;[ \t]*(?:TYPE|FEATURE):[ \t]*support\b/im.test(request.print.gcode || "");
  const note = "Layer " + layer + " of " + layers + "." + (support ? " The slicer marks support structures on this layer." : "");
  return preview ? { note, image: preview } : { note };
});
