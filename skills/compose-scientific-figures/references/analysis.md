# Analysis and chart selection

Read dictionary, task and values before selecting a chart. Preserve original snapshots, column names, units, types and row IDs. Never silently fill missing values, drop duplicates/outliers, substitute missing by 0, change units or map unknown categories to existing labels. Report missing and numeric coercion failures separately. Prefer complete-case filtering only for the columns involved in this operation; keep record of exclusions and counts. Retain duplicate rows unless instructed otherwise and log them. For explicit filtering, write the exact predicate and justification in the plan or editable code.

- Continuous-continuous relation: scatter; show actual paired observations; use linear or log axes only when justified and log requires positive values.
- Ordered numeric/time: line, sorted by numeric/time coordinate, separate groups; do not connect unrelated observations or imply order of nominal categories.
- Group comparison: boxplots for distributions; mean or median bars only when asked; show n and explicit SD, SEM or CI when requested. No inference from SD to significance; for sample n<2 report uncertainty as undefined, not zero.
- Histogram: fixed documented bin edges; count, not density unless requested. Report bin widths, counts and membership.
- Correlations: pairwise Pearson/Spearman only where allowed; display coefficients with pairwise sample counts. Do not imply causality.
- Many groups: use facets or different plots instead of unreadable encoding; use marker/line style as well as color. Avoid pie/area for comparisons, truncated bar baselines, gratuitous dual axes.
- Use axes with exact data units, readable legend, labeled panels, caption with data source, actual transforms and error definition. Use journal-specific dimensions if supplied, otherwise opt for 85 or 175 mm width, >=8 pt at final size, dark text, subdued grid, distinct series. Request explicit units from the case; don't invent.

If regression, confidence intervals, hypothesis tests, PCA, custom axes, specific SQLite queries or composite panels are required, implement the exact requested operation with editable script and output tables; don't pretend the helper supplies them. Run source-specific checks for all reported numeric results. Do not invent missing values or significance.

