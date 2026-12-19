# Samsung Health Analytics

<p align="center">
  <img src="docs/banner.png" alt="Pixel art of a person at a retro computer, with health data flowing from their smartwatch into a dashboard of charts" width="480">
</p>

A Claude plugin that turns your Samsung Health export into the trends the app doesn't show you: a report, a 20-second highlights video, and answers to your questions. Everything runs on your computer.

## What you get

- **A report** comparing two periods (this month vs last, before vs after a move, quarter vs quarter, year vs year), with month-by-month trends, a 24-hour movement clock and three actions.
- **A 20-second video** of your month, quarter, half year or year in one of five themes (retro RPG, Mission Control, Matchday, Newsroom, Field Notes), with sound effects and no music. Ready for WhatsApp.
- **Trips detected automatically** from your phone's timezone, kept out of the comparisons.
- **Answers** to questions like "How has my sleep changed this year?" or "What did my last trip do to my heart rate?"

## Quick start

You need [Claude Code](https://claude.com/claude-code) and [uv](https://docs.astral.sh/uv/).

1. Install the plugin from a terminal:
   ```
   claude plugin marketplace add mo-debugs/samsung-health-analytics-plugin
   claude plugin install samsung-health-analytics@samsung-health-analytics-mcp
   ```
   To get updates later: `claude plugin update samsung-health-analytics@samsung-health-analytics-mcp`.
   If adding the marketplace says its source doesn't match an `extraKnownMarketplaces` entry, an older copy is registered (for example a local folder). Run `claude plugin marketplace remove samsung-health-analytics-mcp`, then the two commands again.
2. Say **"Set up my Samsung Health report."** Claude asks where you'll send the export (Google Drive, OneDrive, Dropbox, iCloud Drive or just Downloads), and how often you want a video and in which theme. It asks once.
3. On your phone: Samsung Health > Settings > **Download personal data**, then **Share** it to that folder.

That's it. Each new export rebuilds the report and video in the background, using 0 tokens. See the [reference](docs/reference.md) for the autopilot, every tool and the command line. A step-by-step [setup guide](docs/setup-guide.pdf) (PDF) walks through it with screenshots.

## Privacy

Your export stays on your computer in a local DuckDB database (`~/.samsung-health/`). Claude only sees averages and comparisons, never raw rows, and the plugin uploads nothing. This is wellness data, not medical advice. [Exactly what runs and sends](docs/reference.md#what-the-plugin-runs-and-sends).

Samsung and Samsung Health are trademarks of Samsung Electronics. This project is independent and not affiliated with or endorsed by Samsung.

## Security

Changes reach `main` only through a pull request approved by the maintainer ([SECURITY.md](SECURITY.md)). Report vulnerabilities privately under **Security > Report a vulnerability**, and never attach your health data.

## Credits

Created by [Mohammed Sarfarazuddin](https://www.linkedin.com/in/mohammedsarfarazuddin). If you use or build on this work, please credit it with a link back to this repository.

Feel free to connect on [LinkedIn](https://www.linkedin.com/in/mohammedsarfarazuddin). Based in Riyadh? Feel free to reach out! I am on my quest to explore the best coffee place in Riyadh :)

## License

[MIT](LICENSE)
