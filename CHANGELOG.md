# Changelog

## v1.5.3 — 2026-12-02

- Make CV sweep segmentation noise-tolerant (hysteresis turnaround detection), normalize AfterMath `segment_starts`, and extract true anodic `[min, max]` bounds across turning-point overshoots and iR-compensated HER vertices.
- Relax optional measured-bounds auto-fitting to 100 mV per side (with ≥50% requested window overlap), removing the fragile single-step cap while keeping the default 0.05–0.40 V H-upd convention unchanged.
- Add an optional **Auto Hupd Limits** (`suggestHupdRange` / `suggest_hupd_range`) button to locate the double-layer minimum in 0.30–0.55 V and fall back to an overlapping cycle/anodic sweep for mid-potential-start CVs.

## v1.5.2 — 2026-11-23

- Add a staggered PEMFC, CV, and ORR letter pattern to the Editorial Grid header.

## v1.5.1 — 2026-11-23

- Balance the Editorial Grid title across lines in both languages.

## v1.5.0 — 2026-11-23

- Add four selectable appearances: Clear Glass, Blue Glass, Classic, and Editorial Grid. Restore the selected appearance independently of language.

## v1.4.1 — 2026-11-23

- Give the Pt monolayer charge unit enough space to display in full on desktop and narrow screens.

## v1.4.0 — 2026-11-23

- Introduce the glass interface and section navigation, with side-by-side import and measurement settings on wider screens.
- Keep plots on high-contrast surfaces and make the comparison table scroll independently on narrow screens.

## v1.3.3 — 2026-11-23

- Default ECSA to the second CV cycle when two or more cycles are available. The cycle picker controls the plot, H-upd calculation and recorded result.
- Use AfterMath segment boundaries when available and preserve the original input for switching cycles and exporting data.

## v1.3.2 — 2026-11-23

- Use acquisition times to organize PAAX test runs. Use CV scan rate and LSV current to distinguish activation, ECSA, N₂ and O₂ measurements. Hide auxiliary curves and exact copies, and open the latest ECSA curve by default when present.
- Allow small, bounded adjustments to H-upd limits and show the measured range when a wider adjustment needs confirmation. Include effective limits in single-sample CSV and workbench JSON.
- Reduce visual rendering cost for long CV plots while retaining all points for calculations.

## v1.3.1 — 2026-11-20

### Pine AfterMath import and CV integration

- Read trace unit metadata from AfterMath data blocks and keep valid entries usable when another trace lacks metadata.
- Label traces with their study names and populate CV scan rate when supported metadata is present.
- Report the measured anodic sweep range when a requested integration limit exceeds the available data. Offer an explicit adjustment for a gap within one recorded step.

### Restored anonymized example

Restore the original anonymized CV, N₂ and O₂ example data under the generic sample name Example. The ECSA and CV/ORR illustrations use those same data; the separate two-sample workbench demo remains synthetic.

### Example curve shape and provenance

- Redraw the synthetic CV example over 0.025–1.2 V with continuous scan reversals, a hydrogen-desorption peak and shoulder, hydrogen adsorption, Pt oxidation and broad Pt-oxide reduction. These are illustrative, not experimental curves.
- Generate single-sample and workbench CV, O₂ and N₂ examples with explicitly synthetic origin. Numerical analysis behavior is unchanged.
- Accept a required command-line Origin project path and optional output directory. The bundled PAAX fixture uses a generic synthetic filename.

### ECSA figure and calculation corrections

- Replace the misleading README CV illustration with a synthetic Pt-like CV showing both hydrogen adsorption and desorption and a separate H-upd baseline/integration diagram. The two-sample demo now has distinct CVs and a cathodic branch with hydrogen adsorption and oxide reduction.
- Preserve the measured anodic curve below the baseline in the integration plot. Insert exact line/baseline crossings before positive-only integration, so shading and numerical charge agree. Results can change when a segment crosses the baseline.
- Fix the legacy Python `ecsa_from_hupd` Pt area and roughness factor, which were 1,000 times too large owing to a mC/C mismatch. Its specific ECSA result was not affected by that unit error. The legacy two-sweep function requires baseline-corrected input.
- Correct the legacy Python two-sweep turning point and interpolate its requested integration boundaries; reject sweeps that do not cover the full interval.
- Correct the synthetic CSV/PAAX CV voltage range and scan-direction dependence. Keep the CSV and PAAX data chains aligned.
- Clarify that a horizontal baseline is an approximation and correct the stale v1.2.2 version labels and overstated standards-compatibility language.

## v1.3.0 — 2026-10-08

- Split O₂ LSV and N₂ background clearing into independent bilingual buttons. Each preserves the other raw dataset and invalidates the previous corrected curve and ORR results.
- Clear both inputs explicitly when restoring a saved sample, preventing background data from leaking between samples.
- Add direct offline PAAX import with trace selection, point counts, unit conversion and CV/O₂/N₂ targets. Reject invalid XML, inconsistent arrays, malformed numeric values and unsupported trace kinds/units; preserve multi-block point order and disambiguate duplicate names.
- Preserve the other LSV dataset when the shared potential-unit setting changes during import.
- Harden the Python PAAX reader with XML parsing, complete numeric validation and block-length checks.
- Add PAAX and independent-clear DOM regressions using bundled and synthetic fixtures; all 18 Python/numerical tests pass.

## v1.2.2 — 2026-10-02

- Add a concise entry page with usage/download links and synthetic comparison preview.
- Move detailed numerical conventions and exports to dedicated documentation; add an explicit BO handoff guide.
- Add reproducible npm lockfile and CI for numerical/parity, DOM and standalone-build checks.
- Synchronize the existing gh-pages deployment with the validated standalone HTML; record its source commit.
- Retain v1.2.1 calculation behavior and every existing feature.


## v1.2.1 — 2026-09-23

- Share the boundary-interpolated, positive-only CV integration between the single-sample tool and workbench. Automatic baseline uses the selected upper integration limit (default 0.40 V); custom limits can therefore change previously reported ECSA.
- Compute SA from full-precision ECSA and clear it when CV inputs are cleared or invalid. Validate loading, scan rate, charge density, baseline and malformed two-column data.
- Suppress ORR metrics and corrected-current points when supplied N₂ background cannot be applied; keep independent valid CV results and comparison samples.
- Use binary-search interpolation and avoid spread-argument limits in large plateau analyses.
- Clip curves to the plot area, honor explicit axis bounds, reject inverted ranges and center labels above comparison legends.
- Verify with 15 numerical/parity tests, DOM interaction regressions, a million-point logarithmic lookup check and a 150,000-point plateau regression. PNG I/O in DOM tests remains mocked.

## v1.2.0 — 2026-09-22

- Open O₂/N₂ LSV inputs by default.
- Add persistent named sample history, renaming, restore-input actions, selection, raw JSON backup/import, duplicate-name handling and CV-only comparison.
- Include sample legends in comparison PNGs; choose CV/LSV comparisons independently.
- Select CV, LSV, Hupd, results and annotations independently in exported figures; retain 16:9 alongside compact layout.
- Reject stale plots after clearing/editing inputs, avoid N₂ endpoint extrapolation, reject internal N₂ gaps, and stop extrapolating evaluation current.
- Clip negative contributions in the manual positive-only Hupd integration; escape SVG labels and tolerate unavailable local storage.
- Add DOM interaction regressions alongside the existing 14 numerical/Python–JavaScript parity tests.

## 2026-09-18 — Offline analysis workbench / export schema 1.0.0

- Added `summary.csv`: one final CSV containing sample metrics plus exact CV and corrected LSV plot points (`metrics`, `cv_point`, `lsv_point`) while preserving all existing exports.
- Added an offline English/Chinese UI switch to the standalone `index.html`; language selection persists locally.

- Added explained Good / Check recommended / Invalid QC, including N₂ coverage, CV repeatability, transport proximity and plateau-selection sensitivity.
- Added contiguous low-derivative diffusion plateau detection, median/MAD/SD and plateau-based E1/2. Removed automatic min(j) fallback; kept explicit manual limiting-current entry and legacy-potential mode.
- Added multi-rpm CSV and JSON Koutecký–Levich analysis, fit plot, signed slope/intercept/jk, R² and optional electron number with explicit transport constants and rad/s conversion.
- Added multi-sample capture/import, ECSA/E1/2/jlim/MA/SA/Tafel comparison table, CV/ORR overlays and plot export.
- Added versioned analysis.json, results.csv, processed_cv.csv and processed_orr.csv, with explicit units, missing-value rules, settings and QC reasons.
- Kept the single-file offline browser distribution; added maintained workbench sources and an embedding/check script. Added equivalent numpy APIs and a command-line workflow.
- Preserved existing formula APIs, original Hupd/manual tools, PNG/CSV exports, CV cycle helpers, PAAX and Origin readers. `half_wave_potential` retains its call signature but now rejects unresolved plateaus rather than using an extreme point.
- Corrected the legacy example's machine-specific PAAX path and outdated README filenames; added numerical and cross-language regression tests.
- Fixed the legacy example adapters for descending-potential interpolation, CV turns containing potential holds, and the bundled CV CSV's ampere-to-density conversion. The calculation/reader APIs remain intact.
