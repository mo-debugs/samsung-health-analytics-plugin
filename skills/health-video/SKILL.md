---
name: health-video
description: Make the ~1 minute monthly highlights video (this month vs last month) from the Samsung Health data, as an animated artifact and an MP4. Use when the user asks for a monthly video, a recap, highlights, or something shareable about their month.
---

# Monthly highlights video

The video is a fixed design in `src/shealth/templates/highlights.html`: 60 seconds, 1080x1920, nine scenes (intro, steps, sleep, heart, clock, changes, moments, actions, outro). It compares one calendar month with the month before, on home days. Your job is the words. Never redesign the video.

## Steps

1. Call `overview`. If there is no data, follow the `health-setup` skill first.
2. Call `video_payload` (pass `month` as `YYYY-MM` if the user names one; the default is the latest complete month). Read `compare.metrics`, `biggest_changes`, `totals`, `best_day`, `best_night`, `trips`, `hourly` and `sleep_timing`.
3. If a trip in `trips` has no confirmed place, ask the user where it was in one short message, or leave it unlabelled (it shows the UTC offset).
4. Write the story. Short: it is read on a phone in a few seconds.
   - `headline`: the month's biggest story with its number. At most 12 words.
   - `subtitle`: one short line, for example "November 2026 vs October 2026, home days only".
   - `captions`: one sentence per scene, at most 14 words, keyed by `steps`, `sleep`, `heart`, `clock`, `changes`, `moments`, `actions`. Each says what the number on screen means; do not repeat the number already shown. Leave a scene out rather than guess.
   - `actions`: exactly 3 items of `{title, target}`. `title` at most 8 words; `target` measurable from next month's export.
   - `trip_labels`: `[{"start": "<trip start>", "label": "<place>"}]`, only places the user confirmed.
5. Call `render_video` with the story. It writes `highlights.html` (plays in the browser) and `highlights.mp4` (takes one to three minutes). Publish the HTML with the Artifact tool, reusing the same path every month so the link stays the same. Give the user the MP4 path.
6. If `render_video` returns `mp4_error`, the HTML is still fine: publish it and tell the user the one command in the error.

## Rules

- Every number you write comes from a tool result. Times like bedtime change by minutes: compute them from `compare.metrics` (`delta` is in hours) or `sleep_timing`, and round the same way the video does.
- Effect sizes below 0.2 mean "no real difference". Do not call them a change.
- Wellness data, not medical advice: describe patterns and suggest habits; never diagnose or name conditions.
