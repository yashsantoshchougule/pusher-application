# OP-08 result — Reports and exports

**Local acceptance passed.** [Task](OP-08-reports-exports.md)

The same normalized capacity result drives Dashboard, History, Reports, JSON, and vector PDF. The five report tests passed, including insufficient tiers, healthy tier aggregation, saturation, historical estimator labeling, and cross-version comparison. The end-to-end smoke verified that a saved one-VU run exposes an unavailable knee and a concrete reason in JSON and produces a vector PDF. The PDF fixture was rendered with Poppler and visually reviewed. Chart labels, legends, axes, the first failure marker, and all three endpoint rows were legible. Poppler emitted font mapping warnings for fallback fonts. The inspected ASCII fixture rendered correctly. The production build passed.
