# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub: **Security > Report a vulnerability** on this repository. Do not open a public issue. You will get a reply within a week.

## How changes get in

- `main` is protected by a ruleset: every change arrives through a pull request, needs an approving review from the code owner (see `.github/CODEOWNERS`), and force pushes and branch deletion are blocked.
- Workflows from forks run only after a maintainer approves them, and the workflow token is read-only.
- Secret scanning with push protection and Dependabot security updates are on.

## Your health data

This project runs locally. The export and the database it builds stay on your machine under `~/.samsung-health/` (or `data/` in the dev container), which `.gitignore` excludes. Never attach an export, a `.duckdb` file or a dashboard with your data to an issue or pull request.
