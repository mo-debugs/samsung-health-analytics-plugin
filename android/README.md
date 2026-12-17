# Health Story for Android

An Android app that turns your own Samsung Health data into the same monthly report the Claude Code
plugin builds, on your phone, with no account and no server.

- **Health Connect** gives automatic updates: steps, distance, floors, heart rate, HRV, sleep stages, workouts.
- **A Samsung Health export** (Settings > Download personal data) adds sleep score, stress and energy score,
  which Health Connect does not carry. The export covers everything up to the day you download it;
  Health Connect fills the days after.
- On the 1st of each month the app compares the month that just ended with the one before and posts
  "Your November recap is ready".

Your data stays in the app's private storage. Nothing is uploaded.

## Layout

| Folder | What it is |
| --- | --- |
| `core/` | The analysis engine in plain Kotlin: export reader, daily model, comparisons, trips, dashboard payload. Builds and tests with just a JDK. |
| `app/` | The Android app: Health Connect, zip import, dashboard WebView, monthly recap. Needs the Android SDK. |

The dashboard template is shared with the Python plugin (`../src/shealth/templates/dashboard.html`).

## Build and test

```bash
./gradlew :core:test            # Kotlin engine against the Python engine's golden output
./gradlew :app:assembleDebug    # the APK (needs ANDROID_HOME or local.properties with sdk.dir)
```

The engine test compares every result with `core/src/test/resources/golden/golden.json`, which the
Python engine writes from a synthetic export (`uv run python scripts/make_golden.py`). If you change
how a number is computed, change both engines and regenerate the golden file.

GitHub Actions runs both steps on every push and attaches the APK to each GitHub release.
