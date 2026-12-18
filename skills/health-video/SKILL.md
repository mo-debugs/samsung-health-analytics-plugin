---
name: health-video
description: Make the ~30 second retro monthly highlights video (this month vs last month) from the Samsung Health data, as an animated artifact and a WhatsApp-ready MP4 with optional voice narration. Use when the user asks for a monthly video, a recap, highlights, or something shareable about their month.
---

# Monthly highlights video

The video is a fixed 16-bit handheld RPG design in `src/shealth/templates/highlights.html`: about 32 seconds, 1080x1920, six scenes (intro, steps, sleep, heart, actions, outro), pixel icons, no faces, no music. It compares one calendar month with the month before, on home days. Your job is the words. Never redesign the video.

## Steps

1. Call `overview`. If there is no data, follow the `health-setup` skill first.
2. Call `video_payload` (pass `month` as `YYYY-MM` if the user names one; the default is the latest complete month). Read `compare.metrics` (with `n` per month), `best_day` and `sleep_timing`.
3. Write the story. It is read on a phone in a few seconds, so keep it short.
   - `headline`: at most 8 words.
   - `captions`: per scene, the line the dialogue box types. At most 10 words, digits are fine ("Best day: 14,085 on Sep 26.").
   - `narration`: per scene, what the voice says. At most 14 words, numbers spelled out ("ninety-six hundred a day"), letters spaced ("H R V"). Lines longer than the scene stretch it; keep the whole video between 30 and 35 seconds.
   - `actions`: exactly 3 quests of `{title, target}`. `title` at most 6 words; `target` measurable from next month's export.
4. Call `render_video`. It writes `highlights.html` (plays in the browser, with the voice after PRESS START) and `highlights.mp4` (about a minute to render). Publish the HTML with the Artifact tool, reusing the same path every month so the link stays the same. Give the user the MP4 path: it is H.264/AAC and posts to WhatsApp as is.
5. No voice installed? The video renders silently. Offer `scripts/get-voice.sh` (downloads Piper's "Ryan" voice, CC BY-NC-SA, into `data/voices/`).
6. If `render_video` returns `mp4_error`, the HTML is still fine: publish it and tell the user the one command in the error.

## Rules

- Every number you write or say comes from a tool result. Check the direction too: a change with a verdict of "no real difference" (effect size below 0.2) is "held steady", not a drop.
- When a month has few recorded nights (`n` in `compare.metrics`), say so on screen or in the reply.
- Wellness data, not medical advice: describe patterns and suggest habits; never diagnose or name conditions.
