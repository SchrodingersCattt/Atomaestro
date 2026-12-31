# Verification checklist

1. Source hash and raw snapshot; effective row counts, exclusion IDs and duplicate policy, query text and units; preserve all actual input columns. Inspect unknowns and error conditions.
2. Compare plot_data.csv and mapping.csv with raw_snapshot.csv. For groups reproduce mean/median/sum/count and SD/SEM from mapped rows; for scatter direct x/y pairs; for line ensure sorted x; histogram membership obeys documented bins; pairwise correlation and n use actual mapped observations. The verify command replays calculations and checks file integrity; it does not certify scientific interpretation.
3. Reopen SVG/PNG/PDF. Inspect axes, legend, series identity, units, caption, error meaning, color/shape contrast, assignment-specific panels, chart dimensions, log positivity, clipping, and readability. Ensure publication-level visual quality and requested format; supplement custom figures where required.
4. Check actual result.json against every original output_contract field, case_id and status, including numerical values and artifact paths. No fabricated confidence or claim of performance against the baseline. Mark unsupported or missing artifacts explicitly; fix valid partial outputs incrementally.


The plot verifier checks the exported text layer (not only the data table): plain axis/category/legend labels must survive rendering, PNG must be nonblank and the PDF must contain an embedded-font record. Mathtext, journal-specific visual layout, and scientific interpretation remain manual checks.
