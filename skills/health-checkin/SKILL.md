---
name: health-checkin
description: Scheduled Samsung Health check-in. Use when a scheduled task (or the user) asks for the monthly or weekly health check-in, to refresh the report and video from the newest export, or to be reminded to export.
---

# Health check-in

This runs unattended, usually from a Claude Desktop scheduled task. Keep it cheap: one tool call, a short reply.

1. Call `refresh_from_inbox` once. Pass `cadence: "weekly"` if the task says weekly, otherwise leave the default (monthly).
2. Reply in at most five lines, using only numbers from the result:
   - **refreshed:** the headline, the `biggest_changes` (label, both values, % change), and the paths to the dashboard and video. Offer to publish the dashboard as an artifact; do not publish without being asked.
   - **unchanged** or **no export in inbox:** if `data_until` is older than the user's period, nudge them warmly, never with guilt: recall one goal or number from last time (`last_goals` in the result), say a fresh export will show whether they kept it up or improved, then the `phone_steps`. Otherwise say there is nothing new.
   - **no data:** give the user `phone_steps` from the result.
3. Do not call other tools, read files or write a new story unless the user replies and asks. Wellness patterns only; never diagnose.

## Setting up the schedule

When the user asks to be reminded or to get the report every month or week, create a local scheduled task in Claude Desktop (it needs local files, so not a cloud task): Code tab > Scheduled > New task, turn on **Only on this computer**, pick this plugin's data folder or any folder, and use the instructions `Run the health-checkin skill.` (add `weekly` for the weekly one). Match the frequency saved in `preferences` (`video_every`, shortest first) instead of asking again. In the task's Edit form choose **Custom**: monthly `0 9 1 * *` (9 AM on the 1st), quarterly `0 9 1 1,4,7,10 *`, half-yearly `0 9 1 1,7 *`, yearly `0 9 2 1 *`. For weekly, choose **Weekly**. Click **Run now** once and choose "always allow" for the samsung-health tools so later runs don't stall. Plugins cannot send phone notifications; the scheduled run's session is the notification.
