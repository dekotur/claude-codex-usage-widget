"""Read subscription limits using the providers' installed clients."""

import codecs
import json
import math
import os
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROVIDERS = ("Codex", "Antigravity", "Claude", "Grok")
REFRESH_SECONDS = 60
DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "LimitsWidget"
HOME = Path.home()
LOCAL = Path(os.environ["LOCALAPPDATA"])
VPN_DEFAULTS = {"enabled": False, "allowed": [], "blocked": [],
                "service": "https://ipv4.icanhazip.com/", "interval": REFRESH_SECONDS, "timeout": 5}
INTERVAL_RANGE = 30, 300  # Readings older than 10 minutes are marked as old.
TIMEOUT_RANGE = 1, 20  # The check must finish before the next one starts.


class SourceError(Exception):
    pass


def vpn_settings(settings):
    """Merge saved VPN settings with the defaults. ValueError names the first wrong value."""
    saved = settings.get("vpnCheck", {})
    if not isinstance(saved, dict):
        raise ValueError("vpnCheck must be an object.")
    options = {**VPN_DEFAULTS, **saved}
    if type(options["enabled"]) is not bool:
        raise ValueError("The check must be on or off.")
    for key in ("allowed", "blocked"):
        if not isinstance(options[key], list):
            raise ValueError(f"The {key} addresses must be a list.")
        for entry in options[key]:
            try:
                IPv4Network(entry if isinstance(entry, str) else "")
            except ValueError:
                raise ValueError(f"{entry} is not an IPv4 address or range.") from None
    if options["enabled"] and not options["allowed"] and not options["blocked"]:
        raise ValueError("Add an address or turn the check off.")
    if not isinstance(options["service"], str) or not re.fullmatch(
            r"https://[a-z0-9.-]+(:\d+)?(/[!-~]*)?", options["service"], re.I | re.A):
        raise ValueError("The address service must be an https:// link.")
    for key, label, (low, high) in (("interval", "Refresh", INTERVAL_RANGE), ("timeout", "Timeout", TIMEOUT_RANGE)):
        if type(options[key]) is not int or not low <= options[key] <= high:
            raise ValueError(f"{label} must be from {low} to {high} seconds.")
    return options


def read_ipv4(options):
    try:
        curl = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"
        result = subprocess.run(
            [str(curl), "-q", "-4", "--noproxy", "*", "--fail", "--silent", "--globoff",
             "--max-time", str(options["timeout"]),
             "--max-filesize", "64", "--header", "Cache-Control: no-cache", options["service"]],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=options["timeout"] + 1, creationflags=subprocess.CREATE_NO_WINDOW)
        return IPv4Address(result.stdout.decode("ascii").strip())
    except (KeyError, OSError, subprocess.SubprocessError, ValueError) as error:
        raise SourceError("Could not verify the VPN address.") from error


def ipv4_listed(ip, entries):
    return any(ip in IPv4Network(entry) for entry in entries)


def ipv4_allowed(ip, options):
    if not ip.is_global or ip.is_multicast or ipv4_listed(ip, options["blocked"]):
        return False
    return not options["allowed"] or ipv4_listed(ip, options["allowed"])


def check_ipv4(settings):
    try:
        options = vpn_settings(settings)
    except ValueError as error:
        raise SourceError(f"Polling paused. Fix the VPN check settings. {error}") from error
    if not options["enabled"]:
        return
    retry = f"Retrying in {options['interval']} seconds."
    try:
        ip = read_ipv4(options)
    except SourceError as error:
        raise SourceError(f"Polling paused. {error} {retry}") from error
    if not ipv4_allowed(ip, options):
        raise SourceError(f"Polling paused. IPv4 {ip} is not allowed. {retry}")


@dataclass(frozen=True)
class Quota:
    left: float | None = None
    reset: datetime | None = None
    period: str = ""
    detail: str = ""
    absent: bool = False


@dataclass(frozen=True)
class ResetCredit:
    title: str
    expires: datetime | None = None


@dataclass(frozen=True)
class ResetCredits:
    count: int
    details: tuple[ResetCredit, ...] = ()


@dataclass(frozen=True)
class Reading:
    short: Quota
    total: Quota
    resets: ResetCredits | None = None


def now():
    return datetime.now(timezone.utc)


def number(value, maximum=100):
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        return None
    return float(value)


def from_used(value):
    used = number(value)
    return 100 - used if used is not None else None


def timestamp(value):
    try:
        if type(value) is int:
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str):
            result = datetime.fromisoformat(value)
            if result.utcoffset() is not None:
                return result.astimezone(timezone.utc)
    except (ValueError, OSError, OverflowError):
        pass
    return None


def percent(left):
    if 0 < left < 1:
        return "<1%"
    return f"{math.floor(left)}%"


def codex_resets(value):
    if not isinstance(value, dict):
        return None
    count = value.get("availableCount")
    if type(count) is not int or count < 0:
        return None
    items = value.get("credits")
    if not count or not isinstance(items, list):
        return ResetCredits(count)
    details = []
    for item in items:
        if not isinstance(item, dict) or item.get("status") != "available":
            continue
        title = item.get("title")
        title = " ".join(title.split())[:100] if isinstance(title, str) else ""
        details.append(ResetCredit(title or "Limit reset", timestamp(item.get("expiresAt"))))
        if len(details) == count:
            break
    return ResetCredits(count, tuple(details))


def codex_reading(body):
    named = body.get("rateLimitsByLimitId") or {}
    limits = named.get("codex") or body.get("rateLimits") or {}
    windows = [window for key in ("primary", "secondary") if isinstance(window := limits.get(key), dict)]

    def find(minutes, period):
        window = next((item for item in windows if item.get("windowDurationMins") == minutes), {})
        return Quota(from_used(window.get("usedPercent")), timestamp(window.get("resetsAt")), period)

    return Reading(find(300, "5 hours"), find(10080, "Week"), codex_resets(body.get("rateLimitResetCredits")))


def antigravity_reading(body):
    command = body.get("command") or {}
    if body.get("status") != "SUCCESS" or command.get("name") != "usage":
        raise SourceError("Antigravity did not report subscription limits.")
    groups = command["data"]["groups"]

    def minimum(window, period):
        values = []
        for group in groups:
            for bucket in group["buckets"]:
                if bucket.get("window") != window:
                    continue
                fraction = number(bucket.get("remaining_fraction"), 1)
                left = None if fraction is None else fraction * 100
                reset = timestamp(bucket.get("reset_time"))
                values.append((left, reset, str(group["name"])[:100]))
        if not values:
            return Quota(period=period)
        detail = "\n".join(f"{group} · {percent(left) if left is not None else 'no data'}"
                           for left, _, group in values)
        if any(left is None for left, _, _ in values):
            return Quota(period=period, detail=detail)
        left, _, _ = min(values, key=lambda group: group[0])
        resets = [reset for _, reset, _ in values if reset is not None]
        return Quota(left, min(resets, default=None), period, detail)

    return Reading(minimum("5h", "5 hours"), minimum("weekly", "Week"))


def grok_reading(body):
    period = {"weekly": "Week", "monthly": "Month"}.get(body.get("period"))
    if body.get("status") != "ok" or not period:
        raise SourceError("Grok did not report a total subscription limit.")
    total = Quota(from_used(body.get("usedPercent")), timestamp(body.get("resetsAt")), period)
    return Reading(Quota(absent=True), total)


CLAUDE_RESET = re.compile(
    r"Resets (?:(\w{3} \d{1,2}), )?(\d{1,2})(?::(\d{2}))?(am|pm) \(([^()]+)\)", re.I)


def claude_reset(line, observed):
    match = CLAUDE_RESET.match(line)
    if not match:
        return None
    date, hour, minute, meridiem, zone = match.groups()
    try:
        local = observed.astimezone(ZoneInfo(zone))
        reset = local.replace(hour=int(hour) % 12 + (12 if meridiem.lower() == "pm" else 0),
                              minute=int(minute or 0), second=0, microsecond=0)
        if date:
            month, day = date.split()
            month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(month) + 1
            year = local.year + (local.month == 12 and month == 1)
            reset = reset.replace(year=year, month=month, day=int(day))
        elif reset < local - timedelta(minutes=1):
            reset += timedelta(days=1)
        return reset.astimezone(timezone.utc)
    except (ValueError, ZoneInfoNotFoundError):
        return None


def claude_reading(screen, observed):
    lines = [line.strip() for line in screen.splitlines() if line.strip()]

    def find(label, period):
        index = next((i for i, line in enumerate(lines) if line.partition(" · ")[0] == label), None)
        if index is None:
            return Quota(period=period)
        if index + 1 >= len(lines):
            return Quota(period=period)
        used = re.fullmatch(r"(\d+(?:\.\d+)?)% used", lines[index + 1])
        reset = lines[index + 2] if index + 2 < len(lines) and lines[index + 2].startswith("Resets ") else ""
        return Quota(from_used(float(used[1])) if used else None, claude_reset(reset, observed), period)

    return Reading(find("Current session", "5 hours"), find("Current week (all models)", "Week"))


def executable(name, settings):
    configured = settings.get(f"{name.lower()}Exe")
    if isinstance(configured, str) and configured:
        path = Path(configured)
        if path.is_absolute() and path.is_file() and path.suffix.lower() == ".exe":
            return str(path)
        raise SourceError("The client path in settings is unavailable.")
    files = {
        "Codex": ("codex", LOCAL / "Programs/OpenAI/Codex/bin/codex.exe", LOCAL / "Programs/Codex/bin/codex.exe"),
        "Antigravity": ("agy", LOCAL / "agy/bin/agy.exe"),
        "Claude": ("claude", HOME / ".local/bin/claude.exe"),
        "Grok": ("grok", HOME / ".grok/bin/grok.exe"),
    }[name]
    command, *paths = files
    for path in paths:
        if path.is_file():
            return str(path)
    for folder in os.get_exec_path():
        if folder and Path(folder).is_absolute():
            command_path = Path(folder) / f"{command}.exe"
            if command_path.is_file():
                return str(command_path)
    raise SourceError(f"Windows could not find {command}.exe.")


def cli_json(exe, arguments, cwd, hidden_desktop=False, *, env=None):
    if hidden_desktop:
        from headless_console import run_hidden_desktop
        result = run_hidden_desktop([exe, *arguments], cwd, 25, env=env)
    else:
        result = subprocess.run([exe, *arguments], cwd=cwd, env=env, encoding="utf-8-sig", errors="replace",
                                capture_output=True, stdin=subprocess.DEVNULL, timeout=25,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise SourceError("The client did not report limits. Check your sign-in and client version.")
    return json.loads(result.stdout)


def codex_live(exe, cwd, settings):
    env = os.environ.copy()
    configured = settings.get("codexHome")
    if isinstance(configured, str) and configured:
        env["CODEX_HOME"] = configured
    elif "CODEX_HOME" not in env and not (HOME / ".codex/auth.json").exists() and (HOME / ".codex-cli/auth.json").exists():
        env["CODEX_HOME"] = str(HOME / ".codex-cli")
    with subprocess.Popen([exe, "app-server"], cwd=cwd, env=env, encoding="utf-8", errors="replace",
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as server:
        replies = queue.Queue()

        def read():
            for line in server.stdout:
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if isinstance(reply, dict) and reply.get("id") in (1, 2):
                    replies.put(reply)
            replies.put({})

        def send(message, reply_id=None):
            server.stdin.write(json.dumps(message) + "\n")
            server.stdin.flush()
            if reply_id:
                reply = replies.get(timeout=15)
                if reply.get("id") != reply_id or not isinstance(reply.get("result"), dict):
                    raise SourceError("Codex did not report limits. Check your Codex sign-in.")
                return reply["result"]

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            send({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "limits_widget", "version": "1.0.0"}}}, 1)
            send({"method": "initialized"})
            return codex_reading(send({"id": 2, "method": "account/rateLimits/read"}, 2))
        finally:
            server.kill()
            reader.join(2)


def claude_live(exe, cwd):
    import pyte

    from headless_console import open_terminal

    rows, columns = 48, 140
    command = [exe, "--safe-mode", "--strict-mcp-config", "--ax-screen-reader", "--permission-mode", "default"]
    decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
    screen = pyte.Screen(columns, rows)
    stream = pyte.Stream(screen)
    command_typed = suggestions_opened = command_sent = False
    text = ""
    with open_terminal(command, cwd, rows, columns) as terminal:
        deadline = time.monotonic() + 24
        while time.monotonic() < deadline:
            try:
                data = terminal.read()
                if not data:
                    break
                stream.feed(decode.decode(data))
            except TimeoutError:
                pass
            text = "\n".join(line.strip() for line in screen.display if line.strip())
            if not command_typed and re.search(r"Claude Code v\d", text) and text.endswith("\n$"):
                terminal.write("/usage")
                command_typed = True
            elif command_typed and not command_sent:
                first = next((line for line in text.splitlines() if line.startswith("/")), "")
                if re.fullmatch(r"/usage\s+Show session cost, plan usage, and activity stats", first):
                    terminal.write("\r")
                    command_sent = True
                elif not suggestions_opened and re.search(r"^\$\s+/usage\n\[\d+ suggestions?\]$", text, re.M):
                    # Claude 2.1.357 initially announces only the count. Down selects the first item.
                    terminal.write("\x1b[B")
                    suggestions_opened = True
            elif command_sent and "What's contributing to your usage?" in text:
                reading = claude_reading(text, now())
                if reading.short.left is not None and reading.total.left is not None:
                    return reading
        if command_sent:
            result = claude_reading(text, now())
            if result.short.left is not None or result.total.left is not None:
                return result
        raise SourceError("Claude did not show limits. Check your sign-in and /usage in Claude Code.")


def fetch(name, settings):
    cwd = DATA_DIR / "clients"
    cwd.mkdir(parents=True, exist_ok=True)
    exe = executable(name, settings)
    try:
        if name == "Codex":
            reading = codex_live(exe, cwd, settings)
        elif name == "Antigravity":
            # The background updater can open Windows Terminal even from a hidden desktop.
            env = dict(os.environ, AGY_CLI_DISABLE_AUTO_UPDATE="true")
            reading = antigravity_reading(cli_json(exe, ["usage", "--json"], cwd, hidden_desktop=True, env=env))
        elif name == "Claude":
            reading = claude_live(exe, cwd)
        else:
            reading = grok_reading(cli_json(exe, ["usage", "--json"], cwd, hidden_desktop=True))
    except (subprocess.TimeoutExpired, queue.Empty) as error:
        raise SourceError("The service took too long to respond.") from error
    except (OSError, EOFError) as error:
        raise SourceError("Windows could not read the client response.") from error
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise SourceError("The client response has an unexpected format.") from error
    if reading.short.left is None and reading.total.left is None:
        raise SourceError("The service did not report percentages. Check your sign-in and plan.")
    return reading
