Download `index.html` from Assets and open it in a browser to work offline.

- Improved CV sweep segmentation to ignore sub-millivolt ADC potential jitter and handle AfterMath segment boundaries and turning-point overshoots (including iR-compensated HER vertices).
- Relaxed measured-limit auto-fitting for ECSA H-upd integration up to 100 mV per side (requiring at least 50% overlap of the requested window), removing the fragile single-step cap while preserving the default 0.05–0.40 V calculation.
- Added an optional **Auto Hupd Limits / 自动定位 Hupd 上下限** button beside **Calculate ECSA** to locate the double-layer minimum in 0.30–0.55 V (via 5-point running median) and update the integration bounds on demand.
- Added automatic fallback to an overlapping cycle or trailing anodic sweep when a CV starts at mid-potential.
