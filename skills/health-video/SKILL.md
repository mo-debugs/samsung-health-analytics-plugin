---
name: health-video
description: Make the ~20 second highlights video of a month, quarter, half year or year against the period before (five themes: retro RPG, space, matchday, newsroom, field notes) from the Samsung Health data, as an animated artifact and a WhatsApp-ready MP4. Use when the user asks for a monthly, quarterly or yearly video, a recap, highlights, or something shareable.
---

# Highlights video

The video is a fixed design in `src/shealth/templates/highlights.html`: about 20 seconds, 1080x1920, seven scenes (intro, steps, workouts, sleep, heart, actions, outro; workouts only when the export has any), icons, no faces, no voice and never music. It compares one period with another, on home days: a month (default), quarter, half year or year with the one before, or with any period of the same kind (`vs`). Your job is the words and the theme. Never redesign the video.

| theme | look | sound effects |
|---|---|---|
| `retro` (default) | 16-bit handheld RPG, pixel world, quests | wind, blips, menu clicks |
| `space` | Mission Control, starfield, telemetry panels | engine rumble, radio static, beeps |
| `match` | floodlit stadium, LED scoreboard | crowd, referee whistle, scoreboard clacks |
| `news` | breaking-news plates and ticker | whooshes, impacts, teletype |
| `notes` | hand-drawn notebook | page flips, pencil scratches, desk clock |

## Steps

1. Call `overview`. If there is no data, follow the `health-setup` skill first.
2. Use the theme and period the user saved at setup (`preferences`); `video_payload` and `render_video` already default to them. Do not ask again. Only pass `theme`, `month`, `kind` or `vs` when the user asks for something else in this request. Call `video_payload`. For other periods pass `month` as a key or `kind` for the latest complete one:

   | user asks for | pass |
   |---|---|
   | a month | `month="2026-09"` |
   | quarter vs quarter | `kind="quarter"` or `month="2026-Q3"` (vs Q2) |
   | first half vs second half | `month="2026-H2"` (vs H1 of the same year) |
   | year vs year | `kind="year"` or `month="2026"` (vs 2025) |
   | same period a year earlier | add `vs`, e.g. `month="2026-Q3", vs="2025-Q3"` |

   Read `compare.metrics` (with `n` per month), `best_day` and `sleep_timing`.
3. Write the story. It is read on a phone in a few seconds, so keep it short.
   - `headline`: at most 8 words.
   - `captions`: per scene, the line the dialogue box types. At most 10 words, digits are fine ("Best day: 14,085 on Sep 26.").
   - Match the theme's voice: quests and "game saved" for retro, mission log for space, match report for match, headlines for news, plain handwritten notes for notes.
   - `actions`: exactly 3 goals of `{title, target}`. `title` at most 6 words; `target` measurable from the next period's export.
4. Call `render_video` with the same `month`, `kind` and `vs`, and `theme`. Sound effects are on (`sound=false` for a silent video). It writes `highlights.html` (plays in the browser after PRESS START) and `highlights.mp4` (about a minute to render). Publish the HTML with the Artifact tool, reusing the same path every month so the link stays the same. Give the user the MP4 path: it is H.264 and posts to WhatsApp as is.
5. If `render_video` returns `mp4_error`, the HTML is still fine: publish it and tell the user the one command in the error.

## Rules

- Every number you write comes from a tool result. Check the direction too: a change with a verdict of "no real difference" (effect size below 0.2) is "held steady", not a drop.
- When a period has few recorded nights (`n` in `compare.metrics`), say so on screen or in the reply.
- Wellness data, not medical advice: describe patterns and suggest habits; never diagnose or name conditions.
