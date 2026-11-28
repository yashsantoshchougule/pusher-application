# PUS-13 — Traffic Setup spacing and control layout differ from the reference

[Master](MASTER.md) · [Plan](PUS-13-traffic-layout.md).

The Traffic Setup route follows the two reference images for the next-run strip, warning, matched-height columns, presets, live schedule, range slider, resource card, and launch footer. Advanced controls remain available within the safety panel. Presets and displayed caps come from the app's current host and tenant limits. The schedule preview uses engine rounding and rejects fractional durations. The duration control uses the API's 5–3,600 second range.

Chrome showed both sections with the reference values in a disposable local draft. The preview used its effective tenant cap. Reducing RAM from 250 to 80 MB reduced 204 VUs to the 150 VU cap and updated the slider. The new profile saved and returned to Dashboard, and a fresh API read confirmed the saved values. Launch was disabled until the sandbox was verified. Save & Launch then completed a one-VU, five-second loopback run and exposed its saved report.

The full backend suite passed 57 tests. All seven frontend tests, the production build and bundle-size gate, and document integrity checks passed.

Result — Resolved in the application.
