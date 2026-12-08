# Chart

Stack: Vanilla HTML/CSS/ES modules served by FastAPI (Python 3.14); no frontend framework or build step; Docker for local run.
Platforms: Web, desktop-first, responsive down to 320 px (tablets and phones stack); dark appearance only.
Visits: on

## Top tasks

1. Compose a 4–8 **Dòng** poem, preview at 0đ, and render Takes — starts on **Bài thơ & Cấu hình Job** (left pane).
2. Compare Takes by **Score** and waveform, override the pick, append Takes, remix at 0đ — starts on **Take & Score** (center pane).
3. Listen, download WAV/MP3, and reopen recent Jobs — starts on **Final** and **Render gần đây** (right pane).

## Users and context

One operator running the console locally at a desk, usually with headphones for Take comparison. Sessions are long and cost-aware because every render spends Gemini credit on TTS/ASR.

## Brand

- Color: Amber `#f59e0b` accent on obsidian `#0b0c0e`, with recessed/elevated surfaces `#0e1013`/`#121417`/`#181a1f`; defined in `pipeline/api/static/styles.css` `:root`. Amber stays the sole accent; green/amber/red are semantic status only.
- Type: System sans (Inter/Geist named but not loaded) for UI; JetBrains Mono/ui-monospace for numerals, IDs, timecode, and console tags; Georgia serif as the poem-editor option. Keep the mono-numeric treatment.
- Keep: the dark-only studio-console identity, compact 13 px density, uppercase tracked pane labels, the three-column composer → Takes → Final layout, and the amber Render CTA.
- Style: none.

## Accepted

- `tracked-caps-label`: uppercase, lightly tracked pane headers are the console's hardware-label system, not decorative eyebrows above every section — 2026-12-02 review waiver.
- `status-dot`: health dots sit beside explicit text (“OK”/“Thiếu”) and carry real state — 2026-12-02 review waiver.
- `decorative-pulse`: the stage dot pulses only while that stage is actually running; it is a live indicator, not ambient motion — 2026-12-02 review waiver.
- `invented-stat`: the initial `0%` and `$0.0000` are real defaults before a Job exists, not claims about data — 2026-12-02 review waiver.
- `sparkle-icon`: the sparkle marks optional inline AI suggestion buttons beside their fields; it does not intercept the composer or replace a core control — 2026-12-02 review waiver.

## Off limits

- Navigation and URL state: adding routing for the selected Job/search/filter is an ask-first change (2026-12-02 review).
- Visual identity: the dark-only palette and console layout are ask-first; do not swap them for a generic light theme.
- Provider/API behavior and business logic stay out of visual treatments.
