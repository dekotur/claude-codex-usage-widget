<h1 align="center">Claude & Codex Usage Widget</h1>

<p align="center">
  Windows desktop widget and tray app that shows how much of your<br>
  <b>Claude Code, Codex, Antigravity and Grok</b> usage limits is left.
</p>

<p align="center">
  <a href="https://github.com/dekotur/claude-codex-usage-widget/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/dekotur/claude-codex-usage-widget"></a>
  <img alt="Windows 11 x64" src="https://img.shields.io/badge/Windows%2011-x64-0078D4">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-2ea44f"></a>
</p>

<p align="center">
  <img src="assets/widget.png" width="820" alt="Usage limits widget for Windows: 5-hour and total limits left for Codex, Antigravity, Claude and Grok, with a tooltip that shows the reset times">
</p>

<p align="center">
  <b>English</b> · <a href="README.ru.md">Русский</a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#how-to-read-the-widget">How to read it</a> ·
  <a href="#vpn-check">VPN check</a> ·
  <a href="#privacy">Privacy</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="#build-from-source">Build</a>
</p>

Stop opening four apps to check your usage. The widget sits on the desktop, under your windows, and shows the **5-hour limit** and the **weekly limit** for each subscription. The same panel opens from the **%** icon next to the clock.

## Features

- **Four services in one panel:** Claude Code, OpenAI Codex, Google Antigravity and Grok.
- **Real numbers from the official clients.** No API keys, no browser cookies, no extra sign-in.
- **Reset times** in the tooltip, plus the early resets that Codex offers.
- **Tray icon.** Hover over it to see the panel on top of any window.
- **Honest states.** Old data gets an asterisk, missing data gets a question mark. A zero is always a real zero.
- **Quiet.** Refreshes every minute, opens no console windows and never takes the focus.
- **Optional VPN check.** Polling pauses when your public IPv4 address is not on your list.

## Install

1. Install and sign in to the clients you use: [Claude Code](https://code.claude.com/docs/en/overview), [Codex CLI](https://github.com/openai/codex), [Antigravity CLI](https://antigravity.google/docs/cli/commands/usage/), Grok CLI. You do not need all four.
2. Download `LimitsWidget-x64.zip` from the [latest release](https://github.com/dekotur/claude-codex-usage-widget/releases/latest).
3. Unpack the whole folder and run `LimitsWidget.exe`. Python is included.

The build is not signed, so Windows SmartScreen may warn you on the first start. Compare the SHA-256 with the one in the release notes, or [build it yourself](#build-from-source).

Right-click the widget or the **%** icon to refresh, move it to the corner, start it with Windows or exit. Drag the widget with the left button.

### Requirements

| Client | Where the limits come from | Tested version |
|---|---|---|
| Claude Code | the `/usage` screen | 2.1.357 |
| Codex | `codex app-server`, `account/rateLimits/read` | 0.177.4 |
| Antigravity | `agy usage --json`, needs 1.5.22 or later | 1.6.1 |
| Grok | `grok usage --json` | 2.0.25 |

The widget is tested on Windows 11 x64. It should run on Windows 10 1809 or later, but nobody has tested that yet. [Tell us](https://github.com/dekotur/claude-codex-usage-widget/issues) if you try it.

## How to read the widget

| Sign | Meaning |
|---|---|
| `78%` | 78% of the limit is left |
| `78%*` | the last known value, the latest refresh failed |
| `—` | the plan has no such limit |
| `?` | no recent data, hover over the row to see why |
| `…` | waiting for data |
| empty **5h** | **Total** is at 0%, so the 5-hour limit does not matter |

**5h** is the 5-hour limit. **Total** is the weekly limit, or the monthly one on some older Grok plans. For Antigravity the widget shows the model group with the least left. The tooltip lists all groups.

## VPN check

<p align="center">
  <img src="assets/settings.png" width="560" alt="VPN check settings: allowed and blocked IPv4 addresses, address service, refresh interval and timeout">
</p>

Turn this on if the clients must run only behind your VPN. Before each refresh the widget asks a web service for your public IPv4 address. If the address is not allowed, or the service does not answer, no client starts and the panel shows **Paused**.

1. Right-click the **%** icon and select **VPN check settings…**
2. Connect the VPN and select **Test**. The window shows your current address.
3. Select **Allow this address**, tick **Check the IPv4 address** and select **Save**.

You can also block addresses, use ranges such as `203.0.113.0/24`, choose another address service and change the refresh interval.

The check has limits. With split tunneling, a client may use another route than the address service does. The check also does not stop requests that have already started.

## Privacy

- The widget reads the limits that the official clients report. It does not read tokens, cookies or session logs.
- It sends no prompts, so it does not run any model for you.
- It has no telemetry. Its only own request is the VPN check, which is off by default.
- Settings stay in `%LOCALAPPDATA%\LimitsWidget\settings.json`.

See [SECURITY.md](SECURITY.md) for details.

## FAQ

### How do I check my Claude usage without opening Claude?

Start the widget. It opens the built-in `/usage` screen of Claude Code in the background once a minute and shows what is left of the 5-hour and weekly limits.

### How do I check my Codex usage limits?

Sign in to the Codex CLI and start the widget. Hover over the Codex row to see the reset times and the available early resets.

### Can I use it with only one service?

Yes. The rows of the other services show `?`.

### Why does a row show a question mark?

Hover over the row. Most often the client is not installed, is not signed in or is too old. The widget needs an `.exe` client. If yours is in an unusual folder, exit the widget and set the full path in `settings.json`:

```json
{
  "codexExe": "C:\\Tools\\codex.exe"
}
```

The other keys are `claudeExe`, `antigravityExe`, `grokExe` and `codexHome`.

### Does it work on macOS or Linux?

No. It uses the Windows desktop and tray directly.

## Build from source

You need Windows and Python 3.12 x64.

```powershell
git clone https://github.com/dekotur/claude-codex-usage-widget.git
cd claude-codex-usage-widget
powershell -NoProfile -ExecutionPolicy Bypass -File .\Build.ps1
```

The app appears in `dist\LimitsWidget`, the archive in `dist\LimitsWidget-x64.zip`.

To see the panel with sample numbers, run `.\.venv\Scripts\python.exe widget.py --sample`.

### Checks

Exit the widget first.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Verify.ps1
```

- `-Live` also reads your real limits.
- `-ShowDesktop` also checks Win+D and changes the foreground window for a few seconds.
- `.\.venv\Scripts\python.exe verify.py --no-window` runs only the checks that need no desktop.
- `.\.venv\Scripts\python.exe verify_quiet.py` watches the build for three refreshes and fails if a console window shows up. Do not switch to a terminal while it runs.

| File | Contents |
|---|---|
| `widget.py` | panel, tooltip, menu, settings window, refresh timing |
| `providers.py` | clients, limit parsing, VPN check |
| `desktop.py` | Windows desktop, tray icon, window placement |
| `headless_console.py` | clients without console windows |

## Contributing

Issues and pull requests are welcome. A new service needs a parser in `providers.py` and a check in `verify.py`. Remove tokens, addresses and account names from logs and screenshots.

## License

[MIT](LICENSE). The build also contains [third-party components](THIRD_PARTY_NOTICES.md).

This is an unofficial project. It is not affiliated with Anthropic, OpenAI, Google or xAI. Product names belong to their owners.
