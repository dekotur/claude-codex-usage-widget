# Security

Report a vulnerability through **Security → Report a vulnerability** in this repository. Please do not open a public issue for it.

Do not post tokens, account pages or your IP address in issues or screenshots.

## What the widget touches

- It starts the official clients you already use and reads the limits they report. It does not read their tokens, browser data or session logs.
- It sends no prompts to any model.
- It writes one file: `%LOCALAPPDATA%\LimitsWidget\settings.json`. The file holds the widget position, the VPN check settings and optional client paths.
- Its only own network request is the optional VPN check. That check is off by default.
- "Start with Windows" adds one value, `LimitsWidget`, under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
