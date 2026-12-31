# Local verification (synthetic inputs only)
Python 3.12, pandas 2.2.3, numpy 2.3.5, matplotlib 3.10.8, Pillow 13.0.0. Run the [plot regression](../scripts/self_test.py), [case workflow regression](../scripts/test_case_workflow.py), and [studio regression](../scripts/test_studio.py) from the Skill directory.
- 10 independent plot executions verified: grouped scatter and numeric line, datetime line, mean/SEM bar, count bar, boxplot, histogram, correlation, SQLite SELECT scatter, and leading-zero category bar.
- Portable snapshot replay preserves leading-zero categories; source copies are byte-checked and re-read before comparing snapshots.
- Independent numeric assertions: group means 2 and 6 with SEM 1, scatter values 1/3/5/7, histogram count 4, pairwise correlation sample n=4.
- Four negative checks: absent column, nonpositive log x, attempted DELETE (SQLite remains unchanged), modified SVG. All correctly refuse verification.
- CSV and SQLite schema inspection checked. PNG 1181×885 at 300 dpi for 100×75 mm test chart. SVG and PDF created and verified for integrity. Example line chart visually inspected.
- No official case has been run locally, no claim of baseline gain or leaderboard score.


## Structure composer verification (2026-12-31)
Chrome headless on local Windows: real drag updates A; axis presets, B capture, inset and triple layout, SVG (19 vector text objects, one embedded PNG), PNG (2126x1323, 180mm, 299.9994 dpi), camera/layout recipe replay, nonblank and distinct view captures. No page errors. ORTEP asymmetric-unit local-view of public MAF-4, not full MOF. Full unit-cell software WebGL initialization exceeded 60 seconds in separate browser test; do not claim it passed. Existing table audit has its original 10 positive + 4 negative cases; no new official benchmark score.

## Final local regression (2026-12-31)
PASS: 10 positive charts, snapshot replay, 4 failure checks, 2 inspections, independent numeric checks.
PASS: exact contract, profiles, cleaning/IDs, derived groups/frequencies, correlation, OLS, PCA, canonical ECharts values, real artifacts, two rejection tests.
The tests use synthetic data only. Closed SQLite connections and deterministic LF serialization ensure platform portability. Unsupported interactive box/errorbar geometry remains static rather than omitting uncertainty. The public local MAF-4 browser demo passed drag synchronization and export in the prior stage (only local view, full software WebGL not validated). These are local tests, not an official score claim.

## Added studio batch regression
On a new synthetic table (four rows, two groups), one declared plan produced group statistics, scatter and box plots, with an exact artifact index, verified nonblank raster and editable SVG text. A missing requested column failed honestly while retaining independently verified analysis and figures. All former plot and case-workflow regression suites passed again. No formal case score was measured by these local checks.
