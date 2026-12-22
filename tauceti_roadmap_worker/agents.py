"""Run the operator's agent on a brief: Codex or Claude, optionally sandboxed.

Port of the maintainer's `agentrun` (dispatch by agent) and `jailrun` (network jail with a proxy
fallback), with the usage-limit handling of the explorer's lane.py. The brief goes to the agent on
stdin; stdout and stderr go to log files that start with a START line and end with an EXIT line.

The agent runs with a minimal environment: HOME, PATH, locale and terminal settings, the agent's
own config directory (CODEX_HOME / CLAUDE_CONFIG_DIR) and its API key if one is set. GitHub tokens
are never passed to an agent; the worker itself does every GitHub write.

Both CLIs stream their events as JSON Lines (`claude -p --output-format stream-json --verbose`,
`codex exec --json`). The raw events are kept beside the log (`run-N.jsonl`); the log itself
(`run-N.out`) gets a readable rendering as they arrive: the agent's messages, the commands and tools
it runs, and any error the CLI reports, but never a tool's output (which can quote anything, a
usage-limit message included). The run's token usage is read from the events (Claude's final
`result` event, Codex's `turn.completed` events), written as a `USAGE` line before the `EXIT` line,
and returned with the result. The models that served a Claude session are read from the events too
(`SessionModels`): a session that changed model part-way gets a `MODEL-CHANGED` line there.

Sandbox profiles (`[sandbox] profile`): "off" (default) runs on the host; "proxy" points the agent's
HTTP(S)_PROXY at the allow-everything-and-log proxy (bundled sandbox/allowproxy.py); "netjail" runs
the agent in a private network namespace whose only route out is that proxy. A requested profile that
cannot run here (no usable jail, nothing listening at the proxy) stops the worker: no agent runs
without the sandbox the configuration asks for. No profile isolates the filesystem or credentials:
the agent runs as the operator, with the operator's home directory and permissions. Claude agents
also get a PreToolUse hook (sandbox/url-guard.py) that refuses to execute fetched content, raw
network tools, proxy changes and credential access in shell commands.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import gc
import json
import math
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .paths import SANDBOX

# Usage-limit messages of the two CLIs, one row each: (what prints it, pattern, failed runs only).
# A run is "limited" when any row matches anywhere in its stdout or stderr, case-insensitively,
# whatever its exit code; the rows marked True are generic service phrases an agent can quote while
# working around them (an HTTP 429 it retried), so they count only when the run exited non-zero.
LIMIT_PATTERNS: tuple[tuple[str, str, bool], ...] = (
    # Claude CLI, credits exhausted: "You're out of usage credits. Switch to another model, or manage
    # usage credits at https://claude.ai/settings/usage?from=cc_cli_limit_message, to continue."
    # (seen 2026-10-21 on stdout, exit 1, after 18 minutes of work)
    ("claude: credits exhausted", r"out of usage credits", False),
    # Claude CLI, every limit message ends with this link text
    ("claude: manage usage credits link", r"manage usage credits", False),
    # Claude CLI, the tracking parameter of that link (survives a reworded sentence)
    ("claude: limit link parameter", r"cc_cli_limit_message", False),
    # Both CLIs: "… usage limit. Switch to another model …" (Claude), "You’ve hit your usage limit.
    # Visit https://chatgpt.com/settings/usage … or try again at Oct 27th, 2026 6:34 AM." (Codex,
    # stderr, exit 1), "usage limit reached"
    ("usage limit", r"usage limit", False),
    # Claude CLI, a per-model or per-window limit: "You've reached your Fable limit. Switch to another
    # model …", "You've hit your weekly limit", "You've hit your 5-hour limit · resets 1:30pm (UTC)"
    # (2026-11-19: the hyphen of "5-hour" was not allowed for, so a run that died on that limit in three
    # seconds counted as an ordinary failure and the next job was started on the same exhausted account)
    ("claude: reached your <model|window> limit", r"(?:hit|reached) your [\w -]*limit", False),
    # Claude CLI, "Your limit will reset at 3pm (Europe/Paris)"
    ("claude: limit will reset", r"limit will reset", False),
    # Claude API key with no credit: "Credit balance is too low"
    ("claude api: credit balance", r"credit balance is too low", False),
    # Codex: "ERROR: Selected model is at capacity. Please try a different model." (stderr, exit 1)
    ("codex: model at capacity", r"model (?:is )?at capacity", False),
    # Claude API overload error type, printed when the CLI gives up on it
    ("claude api: overloaded", r"overloaded_error", True),
    # HTTP 429 spelled out, from either CLI
    ("http: too many requests", r"too many requests", True),
    # HTTP 429 as a status code, with a word that makes it one: a bare "429" is a line number or a
    # page number in the sources the agents quote
    ("http: status 429", r"(?:http|status|error|code)\W{0,3}429\b|\b429\W{0,3}(?:too many|rate)", True),
    # Claude CLI API errors: "API Error: 429 …", "API Error: 529 …"
    ("claude cli: api error 429/5xx", r"API Error: (?:429|5\d\d)", True),
    # "rate limit", "rate-limited", "rate limiting", from either CLI
    ("rate limit", r"rate.?limit", True),
)
LIMIT_ALWAYS = re.compile("|".join(p for _, p, failed_only in LIMIT_PATTERNS if not failed_only), re.I)
LIMIT_ON_FAILURE = re.compile("|".join(p for _, p, _ in LIMIT_PATTERNS), re.I)
LIMIT = LIMIT_ON_FAILURE     # every pattern, for callers that already know the run failed
TRANSIENT = re.compile(r"Request timed out|ECONNRESET|socket hang up|fetch failed|Connection error", re.I)
MESSAGE_WIDTH = 240          # characters of the limit message's line kept for the log
# Service-side, momentary limits: the model is busy right now, not this account's quota. With no reset
# time in the message these pause the family MOMENTARY_PAUSE seconds, not the usage-limit default, and
# the result says so (`AgentResult.momentary`: a lane runs the brief again before it gives the round up).
MOMENTARY = re.compile(r"model (?:is )?at capacity|overloaded_error|too many requests|"
                       r"(?:http|status|error|code)\W{0,3}429\b|\b429\W{0,3}(?:too many|rate)|"
                       r"API Error: (?:429|5\d\d)|rate.?limit", re.I)
MOMENTARY_PAUSE = 300        # seconds

# Reset-time hints, read from the limit message's line and the text after it. Absolute: "resets 3pm
# (Europe/Paris)", "resets Oct 21, 9am", "resets at 3:30pm", "try again at Oct 27th, 2026 6:34 AM",
# "until 6:34 AM", "resets at 15:30 UTC"; relative: "try again in 2 hours 30 minutes", "resets in
# 45 minutes", "retry after 30 seconds"; ISO: "resets at 2026-10-22T03:00:00Z".
_LEAD = r"(?:resets?|resetting|try again|retry|available again|until)\s*(?:at|on)?\s*"
_MONTH = r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
RESET = re.compile(
    _LEAD + r"(?:" + _MONTH + r"\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s*(?:(?P<year>\d{4}),?\s*)?(?:at\s+)?)?"
    r"(?:(?P<hour>\d{1,2})(?::(?P<min>\d{2}))?\s*(?P<ampm>[ap])\.?m\b\.?|(?P<hour24>[01]?\d|2[0-3]):(?P<min24>[0-5]\d)\b)"
    r"\s*(?:\((?P<tz>[^)]+)\)|(?P<utc>UTC|GMT)\b)?", re.I)
RESET_IN = re.compile(_LEAD.replace(r"\s*(?:at|on)?\s*", r"\s+") + r"(?:in|after)\s+"
                      r"(?P<dur>(?:\d+\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b[\s,]*(?:and\s+)?)+)", re.I)
RESET_ISO = re.compile(_LEAD + r"(?P<iso>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)", re.I)
RESET_WINDOW = 600           # characters after the limit message searched for a reset time
PASS_ENV = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM", "TMPDIR", "SSL_CERT_FILE", "ELAN_HOME",
            "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
            "TAUCETI_PROJECT_STATE")
AGENT_ENV = {"codex": ("CODEX_HOME", "OPENAI_API_KEY", "CODEX_API_KEY"),
             "claude": ("CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY")}


@dataclass
class AgentRun:
    agent: str
    model: str
    workdir: Path
    brief: str
    log_out: Path
    log_err: Path
    timeout: int = 6 * 3600
    sandbox_profile: str = "off"
    proxy_url: str = "http://127.0.0.1:3128"
    netjail: str = ""
    claude_hook: bool = True
    settings_dir: Path | None = None
    extra_env: dict = field(default_factory=dict)


@dataclass
class AgentResult:
    exit_code: int
    seconds: float
    limited: bool = False
    momentary: bool = False  # limited by a service-side message (MOMENTARY) that names no reset time
    transient: bool = False
    timed_out: bool = False
    reset_at: dt.datetime | None = None
    message: str = ""       # the first line of the usage-limit message, for the log
    usage: dict = field(default_factory=dict)    # the run's tokens (see `usage_from_events`); {} when unknown
    models: dict[str, int] = field(default_factory=dict)    # Claude: the main loop's assistant events, by model
    model_changed: str = ""  # how the session left the model it started on (`SessionModels.changed`), else ''

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.limited


def agent_env(agent: str, base: dict | None = None, extra: dict | None = None) -> dict:
    base = os.environ if base is None else base
    env = {k: base[k] for k in PASS_ENV + AGENT_ENV.get(agent, ()) if k in base}
    home = base.get("HOME", str(Path.home()))
    path = [f"{home}/.elan/bin", f"{home}/.local/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    extra_path = [p for p in base.get("PATH", "").split(os.pathsep) if p and p not in path]
    env["PATH"] = os.pathsep.join(path + extra_path)
    env.setdefault("LANG", "C.UTF-8")
    env.update(extra or {})
    return env


def proxy_env(url: str) -> dict:
    return {"HTTPS_PROXY": url, "HTTP_PROXY": url, "https_proxy": url, "http_proxy": url, "ALL_PROXY": url,
            "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}


def claude_settings(settings_dir: Path) -> Path:
    """Write the worker settings file with the bundled url-guard hook and return its path."""
    settings_dir.mkdir(parents=True, exist_ok=True)
    guard = SANDBOX / "url-guard.py"
    data = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": f"python3 -I {guard}", "timeout": 10}]}]}}
    path = settings_dir / "claude-worker-settings.json"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


class SandboxUnavailable(SystemExit):
    """The sandbox `[sandbox] profile` asks for cannot run agents on this host. That is so for every
    job, so it ends the worker (exit status 1, the reason on stderr) once the job at hand is released,
    instead of running the agent without it or releasing one job after another."""


def netjail_usable(binary: str) -> bool:
    if not binary or not Path(binary).is_file():
        return False
    try:
        return subprocess.run([binary, "/usr/bin/true"], capture_output=True, timeout=20,
                              env={**os.environ, "NETJAIL_FORWARDER": str(SANDBOX / "nsforward.py")}).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def proxy_listening(url: str) -> bool:
    u = urlparse(url)
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 3128), timeout=3):
            return True
    except (OSError, ValueError):
        return False


def sandbox_problem(profile: str, proxy_url: str, netjail: str) -> str:
    """Why the sandbox profile cannot run an agent on this host, '' when it can (always for "off")."""
    if profile == "netjail" and not netjail:
        return 'profile "netjail" is requested and [sandbox] netjail names no jail binary'
    if profile == "netjail" and not netjail_usable(netjail):
        return (f'profile "netjail" is requested and {netjail} cannot start a jail here (build sandbox/netjail.c '
                "and grant it user namespaces: docs/OPERATORS.md, The sandbox profile)")
    if profile in ("proxy", "netjail") and not proxy_listening(proxy_url):
        return f'profile "{profile}" is requested and nothing listens at {proxy_url} (start sandbox/allowproxy.py)'
    return ""


def command_for(run: AgentRun, base_env: dict | None = None) -> tuple[list[str], dict, Path]:
    """(argv, environment, cwd) for one agent run. Pure apart from writing the Claude settings file."""
    env = agent_env(run.agent, base_env, run.extra_env)
    if run.agent == "codex":
        argv = ["codex", "exec", "-m", run.model, "--skip-git-repo-check", "--json",
                "--dangerously-bypass-approvals-and-sandbox", "-C", str(run.workdir), "-"]
    elif run.agent == "claude":
        argv = ["claude", "-p", "--model", run.model, "--dangerously-skip-permissions",
                "--output-format", "stream-json", "--verbose"]
        if run.claude_hook and run.settings_dir:
            argv += ["--settings", str(claude_settings(run.settings_dir))]
    else:
        raise ValueError(f"unknown agent {run.agent!r}")
    if run.sandbox_profile == "netjail":
        env["NETJAIL_FORWARDER"] = str(SANDBOX / "nsforward.py")
        argv = [run.netjail, *argv]
    elif run.sandbox_profile == "proxy":
        env.update(proxy_env(run.proxy_url))
    return argv, env, run.workdir


def stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def events_path(log_out: Path) -> Path:
    """Where a run's raw JSON events are kept: `run-N.jsonl` beside `run-N.out`."""
    return log_out.with_suffix(".jsonl")


def release_memory() -> None:
    """Give the memory this process freed back to the system. glibc keeps the heap of a long-lived
    process at its high-water mark, so a worker carried what its last heavy step needed for as long
    as it then waited: preparing a brief compares the roadmap with every open one and frees it all
    again, which left 0.76 GB in each worker for the hour its agent ran, where the trim leaves 40 MB
    (2026-11-16, measured). Best effort: another C library has no `malloc_trim`, and then nothing
    is done."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def run_agent(run: AgentRun, launch=None) -> AgentResult:
    """Run the agent on the brief. Its events are rendered into the log as they arrive (`tail` follows
    it) and kept raw beside it; the usage-limit check reads the rendered log and stderr, and the
    token usage comes from the events that report it (the others are not kept in memory), as does the
    record of the models that served the session. `launch` (tests) replaces `subprocess.Popen`. Raises
    SandboxUnavailable, before anything runs, when the requested sandbox cannot run here."""
    problem = sandbox_problem(run.sandbox_profile, run.proxy_url, run.netjail)
    if problem:
        raise SandboxUnavailable(f"sandbox: {problem}; no agent runs without it")
    argv, env, cwd = command_for(run)
    if launch is None and not shutil.which(argv[0]) and not Path(argv[0]).is_file():
        raise FileNotFoundError(f"{argv[0]} is not installed (run `tauceti-roadmap doctor`)")
    run.log_out.parent.mkdir(parents=True, exist_ok=True)
    release_memory()       # the brief is prepared: nothing it needed is held while the agent runs
    started = time.time()
    events: list[dict] = []
    session = SessionModels(asked=run.model if run.agent == "claude" else "")
    reading = Reading()

    def read(stream, out, raw) -> None:
        try:
            _read_events(stream, run.agent, out, raw, events, session, reading)
        except Exception as error:  # what the session answered after this is unread
            with reading.lock:
                reading.lost = reading.lost or type(error).__name__
            _stop_group(proc)       # nobody reads the agent now: it would fill the pipe and wait out the timeout
        finally:
            try:                    # by the thread that read it: see the note where the run ends
                stream.close()
            except (OSError, ValueError, AttributeError):
                pass

    # `out` takes any text: an event may carry half a character.
    with open(run.log_out, "a", encoding="utf-8", errors="backslashreplace") as out, \
            open(run.log_err, "a", encoding="utf-8") as err, \
            open(events_path(run.log_out), "a", encoding="utf-8") as raw:
        out.write(f"START {stamp()} {run.agent} {run.model} {cwd}\n")
        out.flush()
        timed_out = False
        # Its own process group, so that a timeout or an interrupt stops the agent's children too.
        proc = (launch or subprocess.Popen)(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                            text=True, encoding="utf-8", errors="replace", env=env, cwd=cwd,
                                            start_new_session=True)
        feeder = threading.Thread(target=_feed, args=(proc.stdin, run.brief), daemon=True)
        reader = threading.Thread(target=read, args=(proc.stdout, out, raw), daemon=True, name=READER_NAME)
        feeder.start()
        reader.start()
        try:
            code = proc.wait(timeout=run.timeout)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            code, timed_out = 124, True
        except BaseException:              # Ctrl-C or a stop signal: the agent goes too, then the round ends
            _kill_group(proc)
            raise
        finally:
            # The agent's stdout is closed by the reader (when it has read it to its end, has met the first
            # line it does not take, or has failed) and not here. A process the agent left behind can keep
            # the pipe open; the reader is then still inside a read after the wait, and closing the stream
            # from this thread would wait for that process. What the agent itself wrote is expected to
            # have been read by then; the rest of the run does not wait, and its log says that the reader
            # was still at work. Such a reader takes no line after this (the line it is inside is waited
            # for): the log, the events kept and the session's models are the run's alone from here on.
            reader.join(timeout=READER_WAIT)
            still_open = reader.is_alive()
            with reading.lock:
                reading.shut = True
                why = reading.lost
            if why and run.agent == "claude":
                session.lost = why
        if why:
            out.write(f"\nthe agent's events were not read to their end ({why})\n")
        if still_open:
            out.write(f"\n{STILL_OPEN}\n")
        if timed_out:
            out.write("\nwall-clock timeout\n")
        try:
            usage = _usage(run.agent, events)
        except UNREAD_USAGE as error:       # in a shape that is not read: unknown, and the log says so
            usage = {}
            out.write(f"the agent's usage was not read ({type(error).__name__})\n")
        if usage:
            out.write(f"USAGE {json.dumps(usage, sort_keys=True)}\n")
        changed = session.changed()
        if changed:
            out.write(f"MODEL-CHANGED {changed}\n")
        out.write(f"EXIT {code} {stamp()}\n")
    result = classify(code, _text(run.log_out), _text(run.log_err), time.time() - started, timed_out)
    result.usage, result.models, result.model_changed = usage, session.served, changed
    return result


READER_WAIT = 60                # seconds a run waits, after its agent ended, for the end of the agent's events
READER_NAME = "agent-events"    # the thread that reads them
# In the log of a run whose reader was still at work when that wait was over.
STILL_OPEN = "the agent's output was still being read when the wait for its end was over"


@dataclass
class Reading:
    """What the thread that reads an agent's events shares with the run it reads for. The reader holds
    `lock` while it takes one line (the raw file, the log, the events kept, the session's models); the run
    sets `shut` under it before its closing lines, and the reader takes no line after that. A process the
    agent left behind can write into the pipe for as long as it lives: what it writes then is no part of
    the run, and at the first whole line it writes then the reader closes its end of the pipe, so that
    process's later writes fail. `lost` is the error that ended the reading early, set under the lock: the
    run reads it when it shuts the reading, and an error after that is no part of the run either."""
    lock: threading.Lock = field(default_factory=threading.Lock)
    shut: bool = False
    lost: str = ""


def _stop_group(proc) -> None:
    """Kill the agent and every process it started, without waiting for them: for the thread that reads
    the agent's events, when it can read no further. As far as can be told: an agent known to have ended
    is sent nothing (the processes it left behind are not the reader's to stop, and its process id may by
    then be another process's), but the question and the signal are two steps, and the thread that waits
    on the agent can reap it between them. `subprocess.Popen.send_signal` leaves the same gap."""
    try:
        if proc.poll() is not None:
            return
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError, TypeError, OSError):
        try:
            proc.kill()
        except (ProcessLookupError, AttributeError, OSError):
            pass


def _kill_group(proc) -> None:
    """Kill the agent and every process it started (its process group), then reap it."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError, TypeError, OSError):
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def _feed(stdin, brief: str) -> None:
    """Write the brief to the agent's stdin and close it (in a thread: a large brief must not block
    the reader)."""
    try:
        stdin.write(brief)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass


USAGE_EVENTS = ("result", "turn.completed")     # the events `usage_from_events` reads


SYNTHETIC = "<synthetic>"       # the model of an assistant event the CLI writes itself (an API error, a limit message)


FAMILIES = ("fable", "mythos", "opus", "sonnet", "haiku")     # the aliases the CLI resolves to a family's current model


def _model_parts(name: str) -> tuple[str, str, str]:
    """A model's name taken apart: (its id, its release date, its provider version), '' for a part the
    name does not carry. Dropped on the way, as what the CLI, a provider and the service write differently
    for one model: a context-window suffix (`[1m]`), a provider's prefix that ends before `claude-` at a
    `.`, `/` or `:` (`us.anthropic.`, `anthropic/`, a profile's address), `-latest` in the date's place,
    and a minor version `-0` (`claude-opus-4-0` is `claude-opus-4`). The date is `-20251001` or
    `@20251001`, the version `-v1` or `-v1:0` (the number after the colon is dropped)."""
    name = re.sub(r"^.*[./:](?=claude-)", "", re.sub(r"\[[^\]]*\]$", "", name))
    date = version = ""
    while found := re.search(r"(?:[-@](\d{8})|-(v\d+)(?::\d+)?|-latest)$", name):
        date, version, name = date or found.group(1) or "", version or found.group(2) or "", name[:found.start()]
    return re.sub(r"-0$", "", name), date, version


def _same_model(one: str, other: str) -> bool:
    """Whether two names are one model as far as they tell: the same id (`_model_parts`), and no release
    date or provider version that both carry and that differs. A name without a date is any release of
    its id; two names that carry different dates are two models."""
    (id_a, date_a, version_a), (id_b, date_b, version_b) = _model_parts(one), _model_parts(other)
    return (id_a == id_b and (not date_a or not date_b or date_a == date_b)
            and (not version_a or not version_b or version_a == version_b))


def _plain(value) -> str:
    """An identifier of an event as the log may show it: `?` for anything that is not one short word, or
    that the usage-limit check of the log (`LIMIT`) would take for a limit message."""
    text = str(value or "")
    return text if re.fullmatch(r"[\w.:@/\[\]-]{1,80}", text) and not LIMIT.search(text) else "?"


@dataclass
class SessionModels:
    """Which models served a Claude session's main loop. The CLI can move a running session to another
    model by itself (a `model_refusal_fallback` event, then assistant events of the other model), and work
    is recorded under the model its session started on. Sub-agents (events with a `parent_tool_use_id`)
    may run any model and are not counted. Only names and counts are kept, never an event."""
    start: str = ""                                          # the `init` event's model, else the first that answered
    served: dict[str, int] = field(default_factory=dict)     # assistant events of the main loop, by model
    notices: list[str] = field(default_factory=list)         # the changes the CLI announced, as `changed` words them
    announced: set[str] = field(default_factory=set)         # the models those changes went to
    asked: str = ""                                          # the model the worker asked for; '' when it named none
    lost: str = ""                                           # the error that ended the reading of its events early

    def began(self) -> str:
        """The model the session started on, by an id where one is known: the `init` event's model, or,
        when the CLI names the start by no id (an alias it resolved to a deployment's name), the first
        model that answered."""
        if not _model_parts(self.start)[0].startswith("claude-") and self.served:
            return next(iter(self.served))
        return self.start

    def unasked(self) -> bool:
        """Whether the session started on another model than the one asked for, as far as the names tell:
        a full id is compared with the id the session began on (`began`), a family's alias (`opus`) with
        that id's family, and any other name (a deployment's own alias) with nothing. A session that
        names no id anywhere is compared with nothing either."""
        asked, start = _model_parts(self.asked)[0], _model_parts(self.began())[0]
        if not asked or not start.startswith("claude-"):
            return False
        if asked.startswith("claude-"):
            return not _same_model(self.asked, self.began())
        return asked in FAMILIES and not re.search(rf"-{asked}(-|$)", start)

    def read(self, event: dict) -> None:
        if event.get("parent_tool_use_id"):
            return
        kind = (event.get("type"), event.get("subtype"))
        if kind == ("system", "init"):
            self.start = self.start or str(event.get("model") or "")
        elif kind == ("system", "model_refusal_fallback"):
            new, category = event.get("fallback_model"), event.get("api_refusal_category")
            text = (f"{_plain(event.get('original_model'))} -> {_plain(new)} "
                    + (f"(notice: {_plain(category)})" if category else "(notice)"))
            if text not in self.notices:
                self.notices.append(text)
            self.announced.add(str(new or ""))
        elif event.get("type") == "assistant":
            message = event.get("message")
            model = str(message.get("model") or "") if isinstance(message, dict) else ""
            if model and model != SYNTHETIC:
                self.start = self.start or model
                self.served[model] = self.served.get(model, 0) + 1

    def changed(self) -> str:
        """How the session left the model asked for: `a -> b` when it started on another one (`unasked`),
        `a -> b (notice: <category>)` for each change the CLI announced, `a -> b` for a model that answered
        without one (the first twenty, then their number); '' when it started on the model asked for and
        stayed on it. An answer is the session's own when its name is one model with the start's and with the
        first answer's (a start named without a date does not make two dated releases one), or with a model
        the CLI announced. A session whose events were not read to their end (`lost`) counts as changed:
        what it answered after that is not known."""
        began = self.began()
        answered = next((model for model in self.served if _same_model(model, began)), began)
        first = [f"{_plain(self.asked)} -> {_plain(began)}"] if self.unasked() else []
        parts = first + self.notices + [
            f"{_plain(self.start)} -> {_plain(model)}" for model in self.served
            if not (_same_model(model, began) and _same_model(model, answered)
                    or any(_same_model(model, name) for name in self.announced))]
        if self.lost:
            parts.append(f"{_plain(began or self.asked)} -> ? (events not read: {_plain(self.lost)})")
        return "; ".join(parts[:20]) + (f"; and {len(parts) - 20} more" if len(parts) > 20 else "")


EXIT_LINE = re.compile(r"EXIT -?\d+ \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")      # a run's last line, as `run_agent` writes it
CHANGE_NOTE = "model-changed.txt"       # all that `keep_change_note` leaves of a job folder: `last_run_change`'s words


# A line that reads as one the worker closes a run with.
OWN_LINE = re.compile(rf"(?m)^(?=MODEL-CHANGED |{EXIT_LINE.pattern}$)")


def _not_ours(text: str) -> str:
    """`text` for a run's log, with a space before any line of it that would read as one of the worker's
    own closing lines (`MODEL-CHANGED …`, `EXIT <code> <stamp>`): `last_run_change` knows those by their
    place at the start of a line, so nothing an agent says can stand for one."""
    return OWN_LINE.sub(" ", text)


def _regular(path: Path) -> bool:
    """Whether `path` is a file of its own: no link, pipe, device or folder. Nothing else is read here."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _run_number(path: Path) -> int:
    found = re.match(r"run-(\d+)", path.name)
    return int(found.group(1)) if found else 0


def _run_logs(job_dir: Path) -> list[Path]:
    """The job's run logs (`run-N.out`, files of their own only), oldest first by their number."""
    return sorted((p for p in job_dir.glob("run-*.out") if _regular(p)), key=lambda p: (_run_number(p), p.name))


def next_run(job_dir: Path) -> int:
    """The number of the job's next run: one more than the highest that a file of a run there carries (its
    log, its events, its errors: a run appends to all three). Not the logs' count: a folder that kept
    only its newest run's files (`keep_change_note`, stopped half-way) would give a new run a number
    below them, and the newest log by number would stay the old one, or the new run's events would follow
    the old run's in one file."""
    return max((_run_number(p) for p in job_dir.glob("run-*")), default=0) + 1


def last_run_change(job_dir: Path) -> str:
    """How the session of the job's newest run changed model (`SessionModels.changed`), '' when it did not.
    The next round asks here before it keeps anything the run left. A run the worker was stopped under (a
    restart, a kill) never reached its `EXIT` line nor a check of its own: it is read from its events. A
    run that finished says it in its log (the `MODEL-CHANGED` line before `EXIT`), and is asked about all
    the same, because a stop between that line and the lane's `discard` leaves what the run wrote in
    place. A folder with no run log answers with its note (`CHANGE_NOTE`), when the logs of such a run
    were pruned. A run whose log or events cannot be read counts as unchanged; a link, a pipe or a folder
    under one of these names is not read (`_regular`)."""
    runs = _run_logs(job_dir)
    try:
        if not runs:
            if not _regular(job_dir / CHANGE_NOTE):
                return ""
            with open(job_dir / CHANGE_NOTE, encoding="utf-8", errors="replace") as note:
                return note.read(8192).strip()
        with open(runs[-1], "rb") as fh:
            head = fh.readline(4096).decode("utf-8", "replace").rstrip("\n").split(" ", 4)
            window = max(0, fh.seek(0, os.SEEK_END) - 65536)    # the two last lines: `changed` is far shorter
            fh.seek(window)
            tail = fh.read().decode("utf-8", "replace").split("\n")     # as `_not_ours` counts lines
    except OSError:
        return ""
    if window:
        tail = tail[1:]         # the window opened inside a line
    whole = bool(tail) and not tail[-1]     # the log ends with a newline: its last line was written whole
    if whole:
        tail.pop()
    if len(head) < 5 or head[0] != "START" or head[2] != "claude":      # START <stamp> <agent> <model> <cwd>
        return ""
    if whole and tail and EXIT_LINE.fullmatch(tail[-1]):
        said = tail[-2] if len(tail) > 1 else ""
        return said[len("MODEL-CHANGED "):] if said.startswith("MODEL-CHANGED ") else ""
    session = SessionModels(asked=head[3])
    if not _regular(events_path(runs[-1])):
        return ""
    try:
        with open(events_path(runs[-1]), encoding="utf-8", errors="replace") as raw:
            for line in raw:
                if '"model' not in line:        # only the events that name a model: the others are the transcript
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):    # not JSON, or nested deeper than the parser goes
                    continue
                if isinstance(event, dict):
                    session.read(event)
    except OSError:             # no events to read: the run counts as unchanged
        return ""
    return session.changed()


def keep_change_note(job_dir: Path, change: str) -> bool:
    """Reduce a job folder to the note of how its last run's session changed model (`change`, what
    `last_run_change` said of it), so that the job's next round still keeps nothing of that run once its
    logs are gone. Everything but the newest run's log and events goes first (on a full disk that is the
    room the note needs), then the note is written, then that log and last its events. Stopped at any
    point, the folder still answers `last_run_change` the same, and a run of the job after such a stop
    is numbered above the log that stayed (`next_run`), so it is that run which answers from then on.
    Returns whether anything was removed (False for a folder that is its note already). Raises OSError."""
    note, runs = job_dir / CHANGE_NOTE, _run_logs(job_dir)
    last = [runs[-1], events_path(runs[-1])] if runs else []
    removed = False
    with os.scandir(job_dir) as found:
        entries = sorted(found, key=lambda e: e.name)
    for entry in entries:
        if Path(entry.path) in last or (entry.name == CHANGE_NOTE and not runs):
            continue            # with run logs an older note goes too: they are what says it, and it is written anew
        if entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        else:
            os.unlink(entry.path)
        removed = True
    if runs:                    # a folder without them has its note already
        fresh = job_dir / (CHANGE_NOTE + ".new")
        with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644),
                       "w", encoding="utf-8") as fh:
            fh.write(change + "\n")
        os.replace(fresh, note)
    for path in last:
        try:
            os.unlink(path)
            removed = True
        except FileNotFoundError:
            pass
    return removed


def _read_events(stream, agent: str, out, raw, events: list[dict], session: SessionModels | None = None,
                 reading: Reading | None = None) -> None:
    """Read the agent's stdout line by line: write each line raw beside the log, render it into the
    log, and keep the parsed events that carry the usage (`USAGE_EVENTS`), those only; `session`
    counts the models of a Claude run's others. A run's events are its whole transcript, every file it
    read and every tool result: kept parsed until the run ended, they held most of a gigabyte in
    each worker for as long as it worked (2026-11-16: sixteen workers, 13 GB). A line that is
    not JSON is logged too; one that would read as a closing line of the run goes after a space
    (`_not_ours`). With a `reading`, each line is taken under its lock, an error in taking one is noted
    there before the lock is let go, and the reading ends at the first line that arrives after the run
    shut it."""
    for line in stream:
        if reading is None:
            _read_line(line, agent, out, raw, events, session)
            continue
        with reading.lock:
            if reading.shut:
                return
            try:
                _read_line(line, agent, out, raw, events, session)
            except Exception as error:      # said before the lock is let go: a run that waits for it reads this
                reading.lost = reading.lost or type(error).__name__
                raise


def _read_line(line: str, agent: str, out, raw, events: list[dict], session: SessionModels | None) -> None:
    raw.write(line)
    raw.flush()
    try:
        event = json.loads(line)
    except (ValueError, RecursionError):    # not JSON, or nested deeper than the parser goes
        event = None
    if not isinstance(event, dict):
        if line.strip():
            out.write(_not_ours(line if line.endswith("\n") else line + "\n"))
            out.flush()
        return
    if event.get("type") in USAGE_EVENTS:
        events.append(event)
    if session is not None and agent == "claude":
        session.read(event)
    try:
        shown = [str(text) for text in render_event(agent, event)]
    except Exception as error:      # an event of a shape the log cannot show: the reading goes on
        shown = [f"(an event the log cannot show: {type(error).__name__})"]
    for text in shown:
        out.write(_not_ours(text.rstrip("\n")) + "\n")
    out.flush()


TOOL_SUMMARY = 200      # characters of a tool call's input shown in the log


def _short(value) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= TOOL_SUMMARY else text[:TOOL_SUMMARY - 1] + "…"


def render_event(agent: str, event: dict) -> list[str]:
    """The readable lines of one streamed event: the agent's messages, the tools and commands it
    runs, and any error the CLI reports (where usage-limit messages arrive). Tool output, thinking
    and bookkeeping events are not shown."""
    kind = event.get("type")
    if agent == "claude":
        if kind == "assistant":
            lines = []
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text"):
                    lines.append(block["text"])
                elif block.get("type") == "tool_use":
                    data = block.get("input") or {}
                    what = next((data[k] for k in ("command", "file_path", "path", "pattern", "url", "query",
                                                   "description") if data.get(k)), "")
                    tool = block.get("name", "tool")
                    lines.append(f"→ {tool}: {_short(what)}" if what else f"→ {tool}")
            return lines
        if kind == "result" and (event.get("is_error") or event.get("subtype") not in (None, "success")):
            return [str(event.get("result") or event.get("subtype") or "error")]
        return []
    if kind in ("item.started", "item.completed"):
        item = event.get("item") or {}
        itype = item.get("type")
        if itype == "agent_message" and kind == "item.completed":
            return [str(item.get("text") or "")]
        if itype == "command_execution":
            if kind == "item.started":
                return [f"$ {_short(item.get('command', ''))}"]
            code = item.get("exit_code")
            return [f"  (exit {code})"] if code not in (None, 0) else []
        if itype == "error":
            return [str(item.get("message") or "error")]
        if itype == "file_change" and kind == "item.completed":
            paths = [c.get("path", "") for c in item.get("changes") or [] if isinstance(c, dict)]
            return [f"edited {', '.join(p for p in paths if p)}"] if paths else []
        return []
    if kind == "error":
        return [str(event.get("message") or "error")]
    if kind == "turn.failed":
        error = event.get("error") or {}
        return [str(error.get("message") if isinstance(error, dict) else error)]
    return []


USAGE_KEYS = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "thinking_tokens")


def usage_from_events(agent: str, events: list[dict]) -> dict:
    """A run's token usage from its events, in one shape for both CLIs:

    * `input_tokens`: input read without the cache; `cache_read_tokens`, `cache_write_tokens`: input
      read from and written to the prompt cache;
    * `output_tokens`: tokens generated, thinking included; `thinking_tokens`: the thinking part;
    * `cost_usd` (Claude only: the CLI's own figure), `turns` (Claude only).

    Claude reports the run's totals in its final `result` event (summed over models, subagents
    included, from `modelUsage` when present); Codex reports each turn's usage in `turn.completed`,
    with `input_tokens` counting the cached part too. {} when the events carry no usage, or carry it
    in a shape that is not read here (a count or a cost that `int` or `float` does not read, one that is
    below zero once read, a cost that is not finite, a list with entries where the record of the counts
    belongs): the usage is then unknown, and the run it belongs to ends as it would have, with a line in
    its log that says so."""
    try:
        return _usage(agent, events)
    except UNREAD_USAGE:
        return {}


# What `_usage` raises on a shape it does not read.
UNREAD_USAGE = (TypeError, ValueError, AttributeError, OverflowError)


def _count(value) -> int:
    """A count of tokens or turns as the CLIs report it, read as `int` reads it: the CLIs send whole
    numbers, a fraction is cut and digits in a string are their number. Absent, null or empty is 0; a
    count below zero is refused."""
    number = int(value or 0)
    if number < 0:
        raise ValueError("a negative count")
    return number


def _usage(agent: str, events: list[dict]) -> dict:
    if agent == "claude":
        result = next((e for e in reversed(events) if e.get("type") == "result"), None)
        if not result:
            return {}
        out = dict.fromkeys(USAGE_KEYS, 0)
        models = result.get("modelUsage") or {}
        if isinstance(models, dict) and models:
            for m in models.values():
                if not isinstance(m, dict):
                    continue
                out["input_tokens"] += _count(m.get("inputTokens"))
                out["cache_read_tokens"] += _count(m.get("cacheReadInputTokens"))
                out["cache_write_tokens"] += _count(m.get("cacheCreationInputTokens"))
                out["output_tokens"] += _count(m.get("outputTokens"))
                out["thinking_tokens"] += _count(m.get("thinkingTokens"))
            out["models"] = sorted(str(k) for k in models)
        else:
            u = result.get("usage") or {}
            out["input_tokens"] = _count(u.get("input_tokens"))
            out["cache_read_tokens"] = _count(u.get("cache_read_input_tokens"))
            out["cache_write_tokens"] = _count(u.get("cache_creation_input_tokens"))
            out["output_tokens"] = _count(u.get("output_tokens"))
            out["thinking_tokens"] = _count((u.get("output_tokens_details") or {}).get("thinking_tokens"))
        if result.get("total_cost_usd") is not None:
            cost = float(result["total_cost_usd"])
            if not math.isfinite(cost) or cost < 0:
                raise ValueError("a cost that is no amount")
            out["cost_usd"] = round(cost, 6)
        if result.get("num_turns") is not None:
            out["turns"] = _count(result["num_turns"])
        return out
    turns = [e.get("usage") or {} for e in events if e.get("type") == "turn.completed"]
    if not turns:
        return {}
    out = dict.fromkeys(USAGE_KEYS, 0)
    for u in turns:
        cached = _count(u.get("cached_input_tokens"))
        out["input_tokens"] += max(_count(u.get("input_tokens")) - cached, 0)
        out["cache_read_tokens"] += cached
        out["cache_write_tokens"] += _count(u.get("cache_write_input_tokens"))
        out["output_tokens"] += _count(u.get("output_tokens"))
        out["thinking_tokens"] += _count(u.get("reasoning_output_tokens"))
    return out


def classify(code: int, out: str, err: str, seconds: float = 0.0, timed_out: bool = False) -> AgentResult:
    """The result of a run from its exit code and its whole stdout and stderr. A usage limit is
    recognised first, wherever its message appears and whatever the exit code (the Claude CLI
    prints it on stdout and exits 1 after any amount of work; Codex on stderr), so a limited run is
    never a plain failure; its reset time, when the message gives one, is the pause's end. A
    service-side message that gives none is `momentary`: the service failed for a moment, the
    account's quota is not spent."""
    found = limit_message(out, err, code)
    if found:
        line, context = found
        reset_at = reset_time(context)
        momentary = reset_at is None and bool(MOMENTARY.search(line))
        if momentary:
            reset_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=MOMENTARY_PAUSE)
        return AgentResult(exit_code=code, seconds=seconds, limited=True, momentary=momentary, timed_out=timed_out,
                           reset_at=reset_at, message=line)
    tail = out[-6000:] + err[-6000:]
    return AgentResult(exit_code=code, seconds=seconds, timed_out=timed_out,
                       transient=code != 0 and bool(TRANSIENT.search(tail)))


def limit_message(out: str, err: str, code: int) -> tuple[str, str] | None:
    """The usage-limit message in a run's output, if any: (its line, cut to MESSAGE_WIDTH, and the
    text from the match on, for the reset time). Stdout first, then stderr; the whole of each."""
    pattern = LIMIT_ON_FAILURE if code != 0 else LIMIT_ALWAYS
    for text in (out, err):
        m = pattern.search(text)
        if not m:
            continue
        start = text.rfind("\n", 0, m.start()) + 1
        end = text.find("\n", m.end())
        line = text[start:end if end >= 0 else None].strip()
        if len(line) > MESSAGE_WIDTH:
            line = line[:MESSAGE_WIDTH - 1] + "…"
        return line, text[start:m.end() + RESET_WINDOW]
    return None


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def reset_time(text: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """When a usage limit resets, from the CLI's message: an absolute time ("resets 3pm
    (Europe/Paris)", "resets Oct 21, 9am", "try again at Oct 27th, 2026 6:34 AM", "until 15:30
    UTC"), a duration ("try again in 2 hours 30 minutes", "retry after 30 seconds") or an ISO stamp.
    The last hint in the text wins. A clock time without a zone is read in the host's local zone."""
    now = now or dt.datetime.now(dt.timezone.utc)
    hints = [(m.start(), _absolute(m, now)) for m in RESET.finditer(text)]
    hints += [(m.start(), now + _duration(m.group("dur"))) for m in RESET_IN.finditer(text)]
    hints += [(m.start(), _iso(m.group("iso"), now)) for m in RESET_ISO.finditer(text)]
    hints = [(pos, when) for pos, when in hints if when is not None]
    return max(hints)[1] if hints else None


def _absolute(m: re.Match, now: dt.datetime) -> dt.datetime | None:
    tz = None
    if m.group("tz"):
        try:
            tz = ZoneInfo(m.group("tz").strip())
        except (ZoneInfoNotFoundError, ValueError):
            tz = None
    elif m.group("utc"):
        tz = dt.timezone.utc
    local = now.astimezone(tz)
    if m.group("ampm"):
        hour = int(m.group("hour")) % 12 + (12 if m.group("ampm").lower() == "p" else 0)
        minute = int(m.group("min") or 0)
    else:
        hour, minute = int(m.group("hour24")), int(m.group("min24"))
    if hour > 23:
        return None
    if m.group("mon"):
        month = dt.datetime.strptime(m.group("mon")[:3].title(), "%b").month
        year = int(m.group("year")) if m.group("year") else local.year
        try:
            candidate = local.replace(year=year, month=month, day=int(m.group("day")), hour=hour, minute=minute,
                                      second=0, microsecond=0)
        except ValueError:
            return None
        if not m.group("year") and candidate < local - dt.timedelta(days=1):
            candidate = candidate.replace(year=candidate.year + 1)
    else:
        candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local:
            candidate += dt.timedelta(days=1)
    return candidate


def _duration(text: str) -> dt.timedelta:
    seconds = 0
    for amount, unit in re.findall(r"(\d+)\s*([a-z]+)", text, re.I):
        unit = unit.lower()
        seconds += int(amount) * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
    return dt.timedelta(seconds=seconds)


def _iso(text: str, now: dt.datetime) -> dt.datetime | None:
    try:
        when = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=now.astimezone().tzinfo)
