# PC-10 — International PDF names

**Source and priority:** Tenth partially complete item in the Pusher project audit.

ReportLab's Helvetica font substitutes glyphs for Devanagari and CJK project names. Keep the current vector document and select embeddable fallback fonts for those text spans. Shape Devanagari with ReportLab's shaping extra, and use the same font spans when measuring and drawing. Install the fonts in the Linux backend image and use matching script coverage from system fonts in the local Windows runtime. Treat a mixed-script title and an international endpoint name as the regression fixtures.

Verify installed font coverage, embedded font resources, actual PDF rendering, normal export payloads, and the application verification gates. Keep report data and the export API format intact.
