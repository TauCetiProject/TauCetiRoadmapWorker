"""A thin wrapper around the `gh` CLI.

Every GitHub write goes through `GH.write`, so `--dry-run` covers all of them, and so does a fence:
while a lease guards a run (`claims.Heartbeat`), `GH.fence` refuses every write once the lease is
lost; a write that is not a REST call (a git push) asks `check_fence` first. Reads that come
back as an API error object (`{"message": ..., "documentation_url": ...}`), or empty where a body
was expected, raise instead of being taken as data: a rate-limited read once overwrote pull
request descriptions with the error text.

Pull request and issue edits use the REST endpoints (`PATCH repos/.../pulls/N`), not
`gh pr edit`, which fails on repositories that still have classic Projects.

A host may write part of its traffic under a second identity (`Identity`: a GitHub App's token, a budget
of its own, the operator's login when the App is refused).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from dataclasses import dataclass, field


def error_detail(body: str) -> str:
    """What an API error object says beyond its message, as ` [...]` to append to an error: the
    `errors` it lists. `gh api` prints the object on stdout and only its message on stderr, so a
    pull request that existed already read "Validation Failed (HTTP 422)" and nothing told it from
    any other refusal. '' when the body is not such an object or lists nothing."""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    errors = data.get("errors") if isinstance(data, dict) else None
    found = []
    for item in errors if isinstance(errors, list) else []:
        text = item if isinstance(item, str) else (item.get("message") or item.get("code") or "") \
            if isinstance(item, dict) else ""
        if text:
            found.append(str(text))
    return f" [{'; '.join(found)[:300]}]" if found else ""


class GHError(Exception):
    """A GitHub call that failed. `detail` is what GitHub or `gh` answered, apart from the command that was
    sent; None when the error was not built from an answer. `transient` reads the detail where there is
    one: the message also names the command, and a repository path in a command can hold the letters of
    any word (`packages/FineStructureOfL/...` holds those of `EOF`; an issue can have the number 502)."""

    def __init__(self, message: str = "", detail: str | None = None):
        super().__init__(message)
        self.detail = detail


class GHHalt(Exception):
    """GitHub refused the account itself (bad credentials, a suspension, abuse detection, a secondary
    rate limit): every later call is refused locally. Not a GHError, so the handlers that tolerate a
    failed write do not absorb it."""


class GHRateLimited(Exception):
    """The primary rate limit is spent: calls are refused locally until `until` (epoch seconds)."""

    def __init__(self, message: str, until: float):
        super().__init__(message)
        self.until = until


# Answers about the account, not the request: a 403 because an issue is locked is the request's.
HALT = re.compile(r"HTTP 401|Bad credentials|account (?:was|has been|is) suspended", re.IGNORECASE)
# The primary hourly limit and the secondary (burst) limit both pass; a host running several workers
# as one account meets both every day, so they pause the worker rather than halt it (2026-10-27).
RATE_LIMITED = re.compile(r"API rate limit exceeded|rate limit exceeded for|secondary rate limit|abuse detection",
                          re.IGNORECASE)
RATE_PAUSE = 900      # seconds: the CLI's error does not carry the reset time
NOT_MODIFIED = re.compile(r"\bHTTP 304\b")     # the status in `gh`'s error, never a 304 inside a path
# One 401 among good answers is GitHub's own (a token it briefly failed to check), and it halted a whole
# host for half an hour on 2026-11-12. A 401 refuses the request before anything is done, so the same
# request is sent again, a write included, and only a 401 that stands halts. A suspension halts at once.
UNAUTHORIZED = re.compile(r"HTTP 401|Bad credentials", re.IGNORECASE)
SUSPENDED = re.compile(r"account (?:was|has been|is) suspended", re.IGNORECASE)
HALT_CONFIRM = (20, 60)   # seconds before the second and third try of a request GitHub answered 401


# Words of an answer that say "try again". Each is a whole word, `EOF` in capitals only and a status code
# not as the last part of a path or after `#`: an answer can quote the URL that was asked for.
TRANSIENT = re.compile(r"HTTP 5\d\d|(?<![/#\w])50[0-4]\b|\btimed? ?out\b|couldn't respond to your request in time|"
                       r"Server Error|Bad Gateway|Service Unavailable|connection (?:reset|refused)|\b(?-i:EOF)\b",
                       re.IGNORECASE)


def transient(exc: BaseException) -> bool:
    """A GitHub error worth trying again: a 5xx answer, a timeout, a dropped connection. Judged by the
    answer (`GHError.detail`), by the whole message only for an error that carries none."""
    if not isinstance(exc, GHError):
        return False
    detail = getattr(exc, "detail", None)
    return bool(TRANSIENT.search(str(exc) if detail is None else detail))


NOT_FOUND = re.compile(r"\bHTTP 404\b")     # the status GitHub answers, never a 404 inside a path, a number or a sha


def not_found(exc: BaseException) -> bool:
    """Whether GitHub answered this error with HTTP 404: judged, like `transient`, by the answer."""
    if not isinstance(exc, GHError):
        return False
    detail = getattr(exc, "detail", None)
    return bool(NOT_FOUND.search(str(exc) if detail is None else detail))


def looks_like_api_error(text: str) -> bool:
    head = (text or "").lstrip()[:400]
    return head.startswith("{") and ("documentation_url" in head or '"message"' in head) and '"number"' not in head


TOKEN_SECONDS = 1800     # how long a token from `GH.token_command` is used before the command is asked again
TOKEN_RETRY = 300        # seconds a token command that failed is not run again (each write would wait for it)
READ_DELAYS = (2, 5, 15)     # seconds before the second, third and fourth try of a read GitHub answered 5xx or not at all


def check_fence(gh) -> None:
    """Raise as `gh`'s fence does (nothing when it has none)."""
    fence = getattr(gh, "fence", None)
    if fence is not None:
        fence()


SINCE_LISTING = re.compile(r"/issues\?[^ ]*\bsince=")


@dataclass
class GH:
    dry_run: bool = False
    # The host-wide throttle on content writes (`throttle.WriteThrottle`), set once per process by the
    # CLI from the configuration; None writes unthrottled (tests, dry runs, hosted runs without a state dir).
    throttle = None
    timeout: int = 120
    # A listing read whole (`gh api --paginate`) is one process however many pages it follows, so the time
    # of one request does not fit it: the board's listing of every job passed 150 pages and two minutes,
    # and each run skipped every step that begins with that listing (2026-12-04). It gets a limit of its own.
    listing_timeout: int = 900
    read_delays: tuple = READ_DELAYS
    sleep: object = time.sleep
    halt_confirm: tuple = HALT_CONFIRM
    fence: object = None         # called before every write; it raises to refuse the write
    # A second identity: a command that prints a token (an installation token of a GitHub App, say), which
    # every call of this object then carries in place of the caller's own. The token is kept
    # `TOKEN_SECONDS` and never printed (nor shown by `repr`). A command that fails is not run again for
    # `TOKEN_RETRY` seconds. Empty: the caller's own identity (the default).
    token_command: str = ""
    _token: str = field(default="", repr=False)
    _token_at: float = 0.0
    _token_failed: float = 0.0
    _viewer: tuple = ()          # (the time of the token, the login it writes as): `viewer`, kept with the token

    def _env(self) -> dict | None:
        """The environment `gh` runs in: the caller's, with `GH_TOKEN` from `token_command` when there is one."""
        if not self.token_command:
            return None
        now = self.clock()
        if not self._token or now - self._token_at > TOKEN_SECONDS:
            if self._token_failed and now - self._token_failed < TOKEN_RETRY:
                raise GHError(f"token command: failed {now - self._token_failed:.0f} s ago, not run again before "
                              f"{TOKEN_RETRY} s")
            try:
                made = subprocess.run(shlex.split(self.token_command), capture_output=True, text=True, timeout=60,
                                      check=False)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                self._token_failed = now
                raise GHError(f"token command: {type(exc).__name__}") from exc
            token = made.stdout.strip()
            if made.returncode != 0 or not token or "\n" in token:
                self._token_failed = now
                raise GHError(f"token command: exit {made.returncode}, no token")
            self._token, self._token_at, self._token_failed = token, now, 0.0
        return {**os.environ, "GH_TOKEN": self._token}

    def viewer(self) -> str:
        """The login this object writes as, as REST and every reading of a comment names it (`prbatch.login`: an
        App's is `<slug>[bot]`), from GraphQL's `viewer`, which an installation token answers (REST's `user`
        refuses one); '' when GitHub did not say (the probe failed: not verified). With `token_command` the
        answer, a failure included, is kept with the token: the next token is asked again."""
        fresh = not self.token_command or (self._token and self.clock() - self._token_at <= TOKEN_SECONDS)
        if self._viewer and fresh and self._viewer[0] == self._token_at:
            return self._viewer[1]
        from .prbatch import login         # (it reads through this module)
        try:
            found = login((self.graphql("query { viewer { __typename login } }") or {}).get("viewer"))["login"]
        except (GHError, GHHalt, GHRateLimited, ValueError, AttributeError):
            found = ""
        found = "" if found == "ghost" else found
        self._viewer = (self._token_at, found)
        return found

    def _read(self, args: list[str]) -> str:
        """A read (GET), tried again after a transient failure (a 5xx answer, a timeout, a dropped
        connection): a blip never costs a whole run. Writes are not retried here (not idempotent)."""
        for delay in (*self.read_delays, None):
            try:
                return self._run(args)
            except GHError as exc:
                if delay is None or not transient(exc):
                    raise
                self.sleep(delay)
        raise AssertionError("unreachable")

    def available(self) -> bool:
        return shutil.which("gh") is not None

    calls: int = 0               # REST requests made through this object (pages of a paginated listing each count)
    halted: str = ""             # why GitHub refused the account; set once, then nothing more is sent
    paused_until: float = 0.0    # the primary rate limit: nothing is sent before then
    clock: object = time.time

    def _run(self, args: list[str], stdin: str | None = None) -> str:
        if self.halted:
            raise GHHalt(self.halted)
        if self.paused_until > self.clock():
            raise GHRateLimited(f"GitHub's rate limit is spent; nothing is sent before {self.paused_until:.0f}",
                                self.paused_until)
        env = self._env()
        for delay in (*self.halt_confirm, None):
            self.calls += 1
            try:
                result = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True,
                                        timeout=self.listing_timeout if "--paginate" in args else self.timeout,
                                        env=env)
            except (OSError, subprocess.TimeoutExpired) as exc:
                # A timeout's own text repeats the whole command: its detail says only what happened.
                detail = "timed out" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
                raise GHError(f"gh {' '.join(args[:3])}: {exc}", detail) from exc
            if result.returncode == 0:
                return result.stdout
            detail = result.stderr.strip()[:400] + error_detail(result.stdout)
            message = f"gh {' '.join(args[:3])}: {detail}"
            if HALT.search(result.stderr):
                if delay is not None and UNAUTHORIZED.search(result.stderr) and not SUSPENDED.search(result.stderr):
                    self.sleep(delay)
                    self._token = ""            # a token of `token_command` that GitHub refuses is asked for again
                    env = self._env()
                    continue
                self.halted = message
                raise GHHalt(message)
            if RATE_LIMITED.search(result.stderr):
                self.paused_until = self.clock() + RATE_PAUSE
                raise GHRateLimited(message, self.paused_until)
            raise GHError(message, detail)
        raise AssertionError("unreachable")

    # Conditional requests (2026-11-05). GitHub answers a GET that carries the ETag of the last answer
    # with 304 Not Modified when nothing changed, and a 304 does not count against the hourly quota.
    # Almost every read the board and the workers make is a re-read of an unchanged page (job lists,
    # comment threads, pull-request listings), so with `cache_dir` set every plain GET (no `jq`) sends
    # the ETag it holds and keeps the body it got; a paginated listing is read page by page with one
    # ETag per page. Entries are files named by the hash of the path, written atomically, so every
    # worker on the machine may share one directory.
    cache_dir: Path | None = None
    cache_hits: int = 0          # answers taken from the cache after a 304 (requests that cost nothing)

    def _cache_file(self, key: str) -> Path:
        return self.cache_dir / (hashlib.sha1(key.encode()).hexdigest() + ".json")

    def _cached_get(self, path: str) -> str:
        """The body of `GET path`, through the ETag cache: the request carries the stored ETag; a 304
        returns the stored body (and counts as a hit, not a call); a 200 stores body and ETag."""
        entry = None
        file = self._cache_file(path)
        try:
            entry = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            entry = None
        args = ["api", "-i", path]
        if entry and entry.get("etag"):
            args += ["-H", f"If-None-Match: {entry['etag']}"]
        try:
            out = self._read(args)
        except GHError as exc:
            # `gh api` exits 1 on a 304 although it printed the status line; that is the hit we asked for. The
            # status as `gh` reports it (`gh: HTTP 304`, `<message> (HTTP 304)`), never the digits anywhere in
            # the error, whose text carries the path (`repos/o/r/pulls/1304`).
            if entry is not None and NOT_MODIFIED.search(str(exc)) and not RATE_LIMITED.search(str(exc)):
                self.calls -= 1
                self.cache_hits += 1
                return entry["body"]
            raise
        head, sep, body = out.partition("\r\n\r\n")
        if not sep:
            head, sep, body = out.partition("\n\n")
        status = head.split("\n", 1)[0].strip()
        if " 304" in status and entry is not None:
            self.calls -= 1
            self.cache_hits += 1
            return entry["body"]
        etag = ""
        for line in head.splitlines():
            if line.lower().startswith("etag:"):
                etag = line.split(":", 1)[1].strip()
        if etag:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = file.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps({"etag": etag, "body": body}), encoding="utf-8")
                os.replace(tmp, file)
            except OSError:
                pass
        return body

    def _cached_pages(self, path: str) -> list:
        """A paginated listing read page by page through the cache (`per_page=100`, stop at a short page)."""
        sep = "&" if "?" in path else "?"
        base = path if "per_page=" in path else f"{path}{sep}per_page=100"
        items, page = [], 1
        while True:
            body = self._cached_get(f"{base}&page={page}")
            if looks_like_api_error(body):
                raise GHError(f"GET {path}: API error: {body[:200]}", body[:200])
            value = json.loads(body) if body.strip() else []
            chunk = value if isinstance(value, list) else [value]
            items.extend(chunk)
            if len(chunk) < 100 or not isinstance(value, list):
                return items
            page += 1

    def api(self, path: str, *, paginate: bool = False, jq: str | None = None):
        """GET a REST path and return parsed JSON (a list for paginated listings)."""
        # An issue listing `since` a moment that moves (the board's incremental reads) never asks the
        # same path twice: it would leave one cache entry a read and never hit one.
        if (self.cache_dir is not None and jq is None and not path.startswith("graphql")
                and not SINCE_LISTING.search(path)):
            if paginate:
                return self._cached_pages(path)
            body = self._cached_get(path)
            if looks_like_api_error(body):
                raise GHError(f"GET {path}: API error: {body[:200]}", body[:200])
            return json.loads(body) if body.strip() else None
        args = ["api", path]
        if paginate:
            args.insert(1, "--paginate")
        if jq:
            args += ["--jq", jq]
        out = self._read(args)
        if jq:
            return out
        if looks_like_api_error(out):
            raise GHError(f"GET {path}: API error: {out[:200]}", out[:200])
        if paginate:
            # --paginate concatenates JSON arrays; parse each top-level array and join them.
            items, decoder, pos, text, pages = [], json.JSONDecoder(), 0, out.strip(), 0
            while pos < len(text):
                value, end = decoder.raw_decode(text, pos)
                items.extend(value if isinstance(value, list) else [value])
                pos, pages = end, pages + 1
                while pos < len(text) and text[pos].isspace():
                    pos += 1
            self.calls += max(pages - 1, 0)      # every further page was a request of its own
            return items
        return json.loads(out) if out.strip() else None

    def graphql(self, query: str, **variables) -> dict:
        """A GraphQL read: the `data` object of the answer (retried like every read)."""
        args = ["api", "graphql", "-f", f"query={query}"]
        for key, value in variables.items():
            if value is not None:
                args += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
        out = json.loads(self._read(args) or "{}")
        if out.get("errors"):
            raise GHError(f"graphql: {str(out['errors'])[:300]}", str(out["errors"])[:300])
        return out.get("data") or {}

    def write(self, method: str, path: str, payload: dict | None = None) -> dict | None:
        """POST/PATCH/PUT/DELETE a REST path with a JSON payload; prints instead in dry-run mode. The fence
        is asked again after the wait for a write slot: a lease lost meanwhile makes no write."""
        check_fence(self)
        if self.dry_run:
            print(f"[dry-run] {method} {path} {json.dumps(payload or {})[:300]}")
            return None
        if self.throttle is not None:
            self.throttle.wait()
            check_fence(self)
        out = self._run(["api", "-X", method, path, "--input", "-"], stdin=json.dumps(payload or {}))
        return json.loads(out) if out.strip() else None

    def cli_write(self, *args: str) -> str:
        """A `gh` subcommand that writes (for the few operations REST lacks, such as marking a pull
        request ready or back to draft); printed instead in dry-run mode. The fence is asked again after
        the wait for a write slot, as in `write`."""
        check_fence(self)
        if self.dry_run:
            print("[dry-run] gh " + " ".join(args))
            return ""
        if self.throttle is not None:
            self.throttle.wait()
            check_fence(self)
        return self._run(list(args))

    def rate_limit(self, repo: str) -> dict:
        """{remaining, limit, reset} of the token's core REST budget, from the headers of a request
        (for the Actions token: 1,000 per hour per repository), or {} when they cannot be read."""
        try:
            out = self._run(["api", "--include", f"repos/{repo}", "--jq", ".id"])
        except GHError:
            return {}
        found = {}
        for line in out.splitlines():
            name, _, value = line.partition(":")
            key = name.strip().lower()
            if key in ("x-ratelimit-remaining", "x-ratelimit-limit", "x-ratelimit-reset") and value.strip().isdigit():
                found[key.rsplit("-", 1)[1]] = int(value.strip())
        return found

    def login(self) -> str:
        return self._run(["api", "user", "--jq", ".login"]).strip()

    def auth_status(self) -> tuple[bool, str]:
        """(logged in, one line of `gh auth status` worth showing). Never prints a token."""
        try:
            result = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)
        text = (result.stdout + result.stderr).strip()
        first = next((line.strip() for line in text.splitlines() if "Logged in" in line), text[:120])
        return result.returncode == 0, first

    def can_push(self, repo: str) -> bool | None:
        """True/False from the repository's permissions; None when GitHub did not answer the probe
        (a limit, an outage), which is not the same as "cannot push"."""
        try:
            return self._run(["api", f"repos/{repo}", "--jq", ".permissions.push"]).strip() == "true"
        except GHError:
            return None

    def raw_file(self, repo: str, path: str, ref: str = "") -> str:
        """The raw contents of a file at a ref (empty ref = default branch)."""
        suffix = f"?ref={ref}" if ref else ""
        return self._read(["api", f"repos/{repo}/contents/{path}{suffix}", "-H", "Accept: application/vnd.github.raw"])


# Answers that say a second identity may not make a write (a permission its App lacks, a token that could
# not be made): the write is made as the operator instead. Any other failure is the request's own and is
# raised as it would be for the operator.
WRITER_REFUSED = re.compile(r"Resource not accessible by integration|HTTP 403|token command:", re.IGNORECASE)


class Identity:
    """Writes made under a second identity of the host: `writer`, a `GH` whose `token_command` prints a token
    of a GitHub App, with a write budget of its own (`throttle.for_identity`). A write that identity is
    refused (`WRITER_REFUSED`), or cannot make (halted, out of its rate limit, without a token), is made
    under the operator's own login (`gh`) instead, and counted in `refused`: a missing permission slows the
    host and stops nothing. A dry run, and an identity that is the operator's own, write as the operator.
    The operator's fence guards both: it is asked before the write, and by `writer` again after its wait for
    a write slot. The host has two: the board's bookkeeping on its job issues (`board.Board`, `[worker]
    board_token_command`) and the worker's own writes on roadmap pull requests (`pr_writer`, `[worker]
    review_token_command`).

    With `logins`, the identity writes only once the login its token writes as (`GH.viewer`, asked before its
    first write and kept with the token) is one of them; else, and when that login cannot be told, the operator
    writes (`check` says why). Whatever the identity does not write, `say` reports once per process (the first
    refusal, a login that is not listed), each line under the identity's `name`; a writer GitHub halted or
    paused is not asked meanwhile."""

    def __init__(self, gh, writer=None, logins=None, say=None, name: str = "second identity"):
        self.gh = gh
        self.writer = writer or gh
        if self.writer is not gh and getattr(self.writer, "fence", None) is None:
            self.writer.fence = lambda: check_fence(self.gh)    # (asked again after its own wait for a slot)
        self.refused = 0
        self.logins = None if logins is None else {str(x).lower() for x in logins}
        self.name = name
        self.say = say or (lambda line: print(f"warning: {line}", file=sys.stderr))
        self.said: set[str] = set()

    @property
    def dry_run(self) -> bool:
        return self.gh.dry_run

    def write(self, method: str, path: str, payload: dict | None = None) -> dict | None:
        return self._made(lambda g: g.write(method, path, payload))

    def cli_write(self, *args: str) -> str:
        return self._made(lambda g: g.cli_write(*args))

    def check(self) -> str:
        """'' when `writer` may write as far as its login goes (no `logins`, or its token writes as one of them);
        else why the operator writes instead, with the login the token writes as and those it may write as."""
        if self.logins is None:
            return ""
        login = self.writer.viewer()
        if login.lower() in self.logins:
            return ""
        listed = ", ".join(sorted(self.logins)) or "none"
        return (f"its token writes as {login}, which is not a login it may write under ({listed}); the operator's "
                "login writes instead" if login else
                f"the login its token writes as could not be told (it may write under {listed}); the operator's "
                "login writes instead")

    def _once(self, key: str, line: str) -> None:
        if key not in self.said:
            self.said.add(key)
            self.say(f"{self.name}: {line}")

    def _made(self, call):
        if self.writer is self.gh or self.gh.dry_run:
            return call(self.gh)
        check_fence(self.gh)
        why = self.check()
        if why:
            self._once(why, why)
            return call(self.gh)
        if getattr(self.writer, "halted", "") or \
                getattr(self.writer, "paused_until", 0.0) > getattr(self.writer, "clock", time.time)():
            why = "GitHub halted or paused it"      # its own wait for a write slot would be for nothing
        else:
            try:
                return call(self.writer)
            except (GHHalt, GHRateLimited) as exc:
                why = str(exc)
            except GHError as exc:
                if not WRITER_REFUSED.search(str(exc)):
                    raise
                why = str(exc)
        self.refused += 1
        self._once("refused", f"a write was refused ({(why.splitlines() or [''])[0][:160]}); writes it is refused "
                              "are made under the operator's login")
        return call(self.gh)


def pr_writer(ctx):
    """What the worker's own writes on the roadmap repository's pull requests go through: their comments
    (reviews, replies, housekeeping notes; posted, edited and deleted), their labels, the edits of their titles
    and descriptions, and switching them between draft and ready. The host's review identity (`ctx.
    review_identity`, an `Identity`) when it has one, else the operator's `ctx.gh`. Opening a pull request,
    pushing to it, merging it and changing its base stay with `ctx.gh`."""
    return getattr(ctx, "review_identity", None) or ctx.gh
