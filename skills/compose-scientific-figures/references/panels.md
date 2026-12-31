# Compose quantitative publication panels

Use only for a requested multi-panel figure. First render each chart at the same physical width/height and verified DPI with the plot helper. For a 175 mm double-column figure, use paired 86 mm panels with a 3 mm gap. Example plan (paths relative to plan file):
```json
{"panels":[{"directory":"figures/trend","label":"a"},{"directory":"figures/distribution","label":"b"}],"columns":2,"gap_mm":3,"label_band_mm":5,"width_mm":175,"dpi":300}
```
Run [compose_panels.py](../scripts/compose_panels.py) against the explicit plan:
```sh
python scripts/compose_panels.py panel-plan.json --out composed
```
The helper verifies all inputs, retains panel sizes, keeps nested SVG text and vector paths editable, uses unique SVG IDs, generates a matching non-upsampled PNG and caption with panel labels. It refuses a lower-resolution source, inconsistent dimensions or incorrect expected width. The recipe tracks source plot hashes and geometry. Keep individual source figure folders and plans for reproduction; inspect the composite at its actual print size. The component PDFs remain vector, and the composed SVG is vector; the helper does not claim a combined PDF. For quantitative chart + actual structure inset use [structure composition](./structure-composition.md).
