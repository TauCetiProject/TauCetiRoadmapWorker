"""Cooperative leases in a claims namespace, and author/reviewer separation.

A lease is the TauCetiTools format (TauCetiWorker `scripts/claim.sh`): a custom ref
`refs/tauceti-claims/<key>` in a repository every worker can push to, pointing at an orphan commit
whose message is a JSON lease. Acquire, renew, takeover and release are all one atomic primitive,
`git push --force-with-lease=<ref>:<expected>`: an empty expectation is create-only, an oid is a
compare-and-swap, so races have exactly one winner and an expired lease never blocks anyone. A lease
that cannot be read blocks as a live one does, until the host has seen it unchanged for longer than a
lease of its key lives, from its first sight, which the host keeps (`Claims.acquire`).

Keys used by this project (all under `roadmap/<project>/`):

    job/<JOB-ID>       the worker currently doing a job (short TTL, renewed while it runs)
    author/<JOB-ID>    the operator who submitted a design, package or fix (long TTL)

Git ref names may not contain `~`, so `REV-PKG-Name~2` is stored as `REV-PKG-Name_r2`.

Taking a lease is fail-open: a worker whose acquisition fails runs the job unclaimed. Holding one is
not: a `Heartbeat` renews the lease while the run lasts, and once it is lost (taken over, or not
renewed before it expired) the run makes no further GitHub write. Author/reviewer separation is
enforced twice: here, before a worker spends anything on a review, and again by the intake, which
compares the submission's GitHub author with the logins the board recorded for the reviewed jobs.

Namespace choice (as TauCetiWorker): `$CLAIM_REPO` if set; else `repositories.claims` when this
account can push there; else the operator's own fork of the packages repository. A lease excludes
only the workers that share its namespace: leases in two operators' forks exclude nothing between
them, and the board's intake alone decides which of their submissions is taken in.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

NS = "refs/tauceti-claims"
SCHEMA = "tauceti-claim/v1"
JOB_TTL = 3600         # the default `[claims] job_ttl_seconds`
AUTHOR_TTL = 10 * 365 * 24 * 3600
GIT_ID = {"GIT_AUTHOR_NAME": "tauceti-claim", "GIT_AUTHOR_EMAIL": "claim@tauceti.invalid",
          "GIT_COMMITTER_NAME": "tauceti-claim", "GIT_COMMITTER_EMAIL": "claim@tauceti.invalid"}

ACQUIRED, HELD, ERROR = 0, 1, 2
PUSH_TRIES, PUSH_PAUSE = 3, 2.0   # a refused push that left the ref as expected is pushed again, after 2 s, then 4 s
# The file of first sights of unreadable leases (`Claims._sights`): its lock is tried this many times, this
# far apart (two seconds in all), and an entry goes at a write once it is older than its bound by a day.
SIGHT_TRIES, SIGHT_PAUSE, SIGHT_KEEP = 40, 0.05, 24 * 3600


def boot_id() -> str:
    """This boot of the host, from which the steady clock (`time.monotonic`) counts ('' when it cannot be read)."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _when(value) -> bool:
    """A time of the file of first sights: a finite positive number."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _sight(entry) -> bool:
    """An entry of the file of first sights (`Claims._sights`); anything else counts as none."""
    return (isinstance(entry, dict) and isinstance(entry.get("oid"), str) and isinstance(entry.get("boot"), str)
            and all(_when(entry.get(name)) for name in ("at", "steady", "bound")))


def _read_sights(fd: int) -> str:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks = []
    while chunk := os.read(fd, 1 << 16):
        chunks.append(chunk)
    return b"".join(chunks).decode("utf-8")


def _write_sights(fd: int, text: str) -> None:
    data = text.encode("utf-8")
    done = 0
    while done < len(data):
        done += os.pwrite(fd, data[done:], done)
    os.ftruncate(fd, len(data))


def ref_safe(job_id: str) -> str:
    return job_id.replace("~", "_r")


def job_key(project: str, job_id: str) -> str:
    return f"roadmap/{project}/job/{ref_safe(job_id)}"


def author_key(project: str, job_id: str) -> str:
    return f"roadmap/{project}/author/{ref_safe(job_id)}"


def lease_payload(key: str, owner: str, operator: str, project: str, ttl: int, now: int,
                  host: str = "", pid: int = 0, extra: dict | None = None) -> dict:
    return {"schema": SCHEMA, "owner": owner, "operator": operator, "project": project, "host": host or socket.gethostname(),
            "pid": pid or os.getpid(), "acquired_at": now, "expires_at": now + ttl, "resource": key, **(extra or {})}


def lease_live(lease: dict | None, now: int) -> bool:
    try:
        return bool(lease) and int(lease.get("expires_at", 0)) > now
    except (TypeError, ValueError):
        return False


def held_by_other(lease: dict | None, owner: str, now: int) -> bool:
    return lease_live(lease, now) and lease.get("owner") != owner


SEPARATION = ("operator", "agent")


def authorship(record) -> tuple[str, str, str]:
    """(operator, agent, model) from an author record (a login, or a dict with those keys)."""
    if isinstance(record, dict):
        return (str(record.get("operator") or record.get("login") or ""), str(record.get("agent") or ""),
                str(record.get("model") or ""))
    return (str(record or ""), "", "")


# Agents (worker CLIs and the names browser reviewers sign with) by the family of models behind them.
FAMILIES = {"codex": "openai", "chatgpt": "openai", "gpt": "openai", "openai": "openai",
            "claude": "anthropic", "fable": "anthropic", "opus": "anthropic", "sonnet": "anthropic"}


def family(agent: str) -> str:
    """The model family of an agent name (`codex` and `chatgpt` are both OpenAI's); an unknown name is
    its own family."""
    name = (agent or "").strip().lower()
    return FAMILIES.get(name) or FAMILIES.get(name.split("-")[0]) or name


def family_names(agent: str) -> list[str]:
    """The agent names of `agent`'s family of models, `agent` first."""
    return [agent] + [name for name, fam in FAMILIES.items() if fam == family(agent) and name != agent]


def independent(mode: str, reviewer: tuple[str, str, str], author: tuple[str, str, str]) -> bool:
    """Whether a reviewer (operator, agent, model) is independent of an author. Another operator
    always is, except in `family` mode. In `agent` mode (a single-operator project) the same operator
    is too, when the reviewing agent and model differ from the authoring ones recorded for the job: an
    author record that lacks its agent or its model, or a reviewer without an agent, never counts as
    different, and a reviewer without a model (a browser comment names its agent only) differs only
    when its agent does. In `family` mode the reviewing agent's model
    family must differ from the authoring agent's (`family`), whoever the operators are: different
    families find different defects; an author record without its agent falls back to another
    operator."""
    if mode == "family" and author[1]:
        return bool(reviewer[1]) and family(reviewer[1]) != family(author[1])
    if not author[0] or reviewer[0].lower() != author[0].lower():
        return True
    return (mode == "agent" and bool(author[1] and author[2] and reviewer[1])
            and (reviewer[1] != author[1] or bool(reviewer[2]) and reviewer[2] != author[2]))


def separation_problem(review_independent_of: list[str], operator: str, recorded: dict, mode: str = "operator",
                       agent: str = "", model: str = "") -> str:
    """'' when `operator` (running `agent` and `model`) may take a job independent of the listed
    jobs, else the reason. `recorded` maps job id -> its author record (a login, or a dict with
    operator, agent and model)."""
    clash = [jid for jid in review_independent_of
             if jid in recorded and not independent(mode, (operator, agent, model), authorship(recorded[jid]))]
    if not clash:
        return ""
    if mode == "agent":
        return (f"operator {operator} authored {', '.join(clash)} with the same agent and model as this reviewer "
                f"({agent}, {model}), or none recorded")
    if mode == "family":
        return f"{', '.join(clash)} was written by the {family(agent)} family of models too, or by this operator"
    return f"operator {operator} authored {', '.join(clash)}"


@dataclass
class Claims:
    repo: str
    gitdir: Path
    owner: str
    operator: str
    project: str
    dry_run: bool = False
    last_push_error: str = ""      # git's words for the last refused lease push (diagnostics only)
    clock: object = None            # the wall clock a lease that cannot be read is waited out by (`time.time`)
    steady: object = None           # ... and the steady clock beside it (`time.monotonic`), within one boot
    boot: object = None             # this boot of the host (`boot_id`)
    unread: dict = field(default_factory=dict)      # first sights (`_sights`) the file does not hold
    replaced: dict = field(default_factory=dict)    # key -> the lease the last acquisition of it replaced, or None
    held_unread: bool = False       # the last acquisition answered HELD for a lease it could not read

    # -- plumbing (git, with gh as the credential helper so no global setup is needed) --
    def _git(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ID, "GIT_TERMINAL_PROMPT": "0"}
        cmd = ["git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
               "-C", str(self.gitdir), *args]
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env, timeout=120)

    def ensure_repo(self) -> None:
        if not self.gitdir.is_dir():
            self.gitdir.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", "--bare", str(self.gitdir)], check=True, capture_output=True)
        url = f"https://github.com/{self.repo}"
        if self._git("remote", "get-url", "origin").returncode != 0:
            self._git("remote", "add", "origin", url)
        self._git("remote", "set-url", "origin", url)

    def _ref(self, key: str) -> str:
        return f"{NS}/{key}"

    def _remote(self, ref: str) -> str | None:
        """The oid the namespace holds at `ref` ('' when it has none), or None when it cannot be read."""
        out = self._git("ls-remote", "origin", ref)
        if out.returncode != 0:
            return None
        return out.stdout.split()[0] if out.stdout.strip() else ""

    def remote_oid(self, ref: str) -> str:
        return self._remote(ref) or ""

    def lease_at(self, oid: str, ref: str) -> dict | None:
        """The lease the commit `oid` holds (fetched from `ref` when it is not here yet); None when the
        commit cannot be read or holds no lease."""
        if self._git("cat-file", "-e", oid).returncode != 0:
            self._git("fetch", "-q", "--no-tags", "origin", ref)
        out = self._git("cat-file", "commit", oid)
        if out.returncode != 0:
            return None
        message = out.stdout.split("\n\n", 1)[1] if "\n\n" in out.stdout else ""
        try:
            lease = json.loads(message)
        except ValueError:
            return None
        return lease if isinstance(lease, dict) else None

    def _build(self, payload: dict) -> str:
        """The oid of a new lease commit holding `payload`. Raises `subprocess.CalledProcessError` when git
        cannot write it (a full disk) or gives no oid: a push of an empty oid deletes the ref, so `acquire` and
        `renew` answer ERROR instead and `release` writes nothing, and the ref stays as it was."""
        tree = self._git("hash-object", "-t", "tree", "-w", "--stdin", stdin="")
        if tree.returncode != 0 or not tree.stdout.strip():
            raise subprocess.CalledProcessError(tree.returncode or 1, "git hash-object", tree.stdout, tree.stderr)
        made = self._git("commit-tree", tree.stdout.strip(), stdin=json.dumps(payload, sort_keys=True))
        if made.returncode != 0 or not made.stdout.strip():
            raise subprocess.CalledProcessError(made.returncode or 1, "git commit-tree", made.stdout, made.stderr)
        return made.stdout.strip()

    def _push_cas(self, ref: str, expected: str, new: str) -> int:
        if self.dry_run:
            print(f"[dry-run] lease push {ref} (expected {expected or 'absent'})")
            return ACQUIRED
        for attempt in range(PUSH_TRIES):
            out = self._git("push", f"--force-with-lease={ref}:{expected}", "origin", f"{new}:{ref}")
            if out.returncode == 0:
                self.last_push_error = ""
                return ACQUIRED
            self.last_push_error = " ".join((out.stdout + out.stderr).split())[:300]
            status = self._after_refused_push(ref, expected)
            if status != ERROR or self._remote(ref) != expected or attempt == PUSH_TRIES - 1:
                return status
            time.sleep(PUSH_PAUSE * (attempt + 1))      # the ref is as we expected: the push itself failed; once more
        return ERROR

    def _after_refused_push(self, ref: str, expected: str) -> int:
        """What a refused compare-and-swap means, read from the namespace rather than from git's
        words: `failed to push some refs` is also what a 5xx, a lock held by a concurrent push to the
        repository or a dropped connection say, and three one-off reviewers once lost 45 minutes of
        work each to renewals refused in the same second while their leases stood untouched. ACQUIRED
        when the ref now holds our own lease (a concurrent write of ours won); HELD when another owner
        holds a live lease, or when the ref moved from what we expected to nothing (released under us);
        ERROR when the ref still holds what we expected (the push failed for a reason of its own; the
        lease is as it was) or when the namespace cannot be read."""
        now = int(time.time())
        cur = self._remote(ref)
        if cur is None or cur == expected:
            return ERROR
        lease = self.lease_at(cur, ref) if cur else None
        if cur and lease is None:
            return ERROR
        if lease and lease.get("owner") == self.owner:
            return ACQUIRED if lease_live(lease, now) else ERROR
        return HELD

    # -- the lease protocol --
    def acquire(self, key: str, ttl: int = JOB_TTL, extra: dict | None = None, longest: int = 0) -> int:
        """0 acquired (or renewed our own) · 1 held by another · 2 error (proceed unclaimed, fail-open).

        A ref whose lease cannot be read (its commit could not be fetched, or holds no lease) is held,
        neither free nor expired: a holder whose lease this run cannot read may be alive. So is one that
        another run's push took between this run's read and its own push, when that run's lease cannot be
        read either (`_after_refused_push` says ERROR then: the ref moved); `held_unread` says so. Only
        once this host has seen that same oid unreadable for longer than `longest` seconds (`ttl` when 0:
        the longest lifetime a lease of `key` has), counted from its first failed read, which the host
        keeps (`_sights`) for every call and every process, is it taken (`_outwaited`): a live holder
        renews, which writes another oid and starts the wait again, so the lease of that oid has run out
        by then. `replaced`: key -> the lease the acquisition replaced (None: no ref, or
        one whose lease could not be read), which carries what the release before it left (`release`'s
        `record`)."""
        self.held_unread = False
        try:
            self.ensure_repo()
            ref, now = self._ref(key), int(time.time())
            cur = self.remote_oid(ref)
            lease = self.lease_at(cur, ref) if cur else None
            if cur and lease is None and not self._outwaited(ref, cur, longest or ttl):
                self.held_unread = True
                return HELD
            self._forget(ref)
            if cur and held_by_other(lease, self.owner, now):
                return HELD
            new = self._build(lease_payload(key, self.owner, self.operator, self.project, ttl, now, extra=extra))
            status = self._push_cas(ref, cur, new)
            if status == ACQUIRED:
                self.replaced[key] = lease
            elif status == ERROR and self._remote(ref) not in (None, cur):
                self.held_unread = True
                return HELD         # (another run's push won, and its lease could not be read: held, as above)
            return status
        except (OSError, subprocess.SubprocessError):
            return ERROR

    def _now(self) -> tuple[float, float, str]:
        """(the wall clock, the steady clock, the boot id) now."""
        return (self.clock or time.time)(), (self.steady or time.monotonic)(), (self.boot or boot_id)()

    def _outwaited(self, ref: str, oid: str, longest: int) -> bool:
        """Whether this host has seen `oid` at `ref`, its lease unreadable, for longer than `longest`
        seconds from its first sight of it (`_sights`); a first sight of it (or of another oid) starts the
        count. Within one boot of the host that long must have passed on the wall clock and on the steady
        clock alike, so a wall clock set forward takes nothing early, and one set back makes the wait
        longer; after a restart of the host (another boot id, or a steady clock behind the first sight),
        on the wall clock alone."""
        wall, steady, boot = self._now()
        with self._sights() as seen:
            first = seen.get(ref)
            if not _sight(first) or first["oid"] != oid:
                seen[ref] = {"oid": oid, "at": wall, "steady": steady, "boot": boot, "bound": longest}
                return False
            first["bound"] = max(first["bound"], longest)
            same = first["boot"] == boot and steady >= first["steady"]
            return wall - first["at"] > longest and (not same or steady - first["steady"] > longest)

    def sighted(self, key: str) -> bool:
        """Whether this host keeps a first sight of an unreadable lease at `key`: it has waited for one there
        (`boardpr.claim`)."""
        with self._sights() as seen:
            return _sight(seen.get(self._ref(key)))

    def _forget(self, ref: str) -> None:
        """Drops the first sight of an unreadable lease at `ref` (its lease reads again). The file is locked
        and written only when it names `ref`."""
        self.unread.pop(ref, None)
        path = self._sights_file()
        try:
            named = path is not None and json.dumps(ref) in path.read_text(encoding="utf-8")
        except (OSError, ValueError):
            named = False
        if named:
            with self._sights() as seen:
                seen.pop(ref, None)

    def _sights_file(self) -> Path | None:
        """The file in which this host keeps its first sights of unreadable leases: beside the namespace's
        git directory, in the state directory (`open_claims`, `intake.board_lock`)."""
        return Path(f"{self.gitdir}.unread.json") if isinstance(self.gitdir, (str, os.PathLike)) else None

    def _locked(self) -> int | None:
        """The file of first sights, opened and locked; None when it cannot be opened, or another process
        holds its lock longer than `SIGHT_TRIES` tries `SIGHT_PAUSE` seconds apart."""
        path = self._sights_file()
        if path is None:
            return None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return None
        for attempt in range(SIGHT_TRIES):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if attempt < SIGHT_TRIES - 1:
                    time.sleep(SIGHT_PAUSE)
            except OSError:
                break
        os.close(fd)
        return None

    @contextmanager
    def _sights(self):
        """ref -> {"oid", "at", "steady", "boot", "bound"}: the first sight on this host of the oid at a ref
        whose lease could not be read, when (the wall clock, the steady clock and the boot it counts in), and
        the longest bound it was waited out by; kept in `_sights_file` under a lock, so that every `Claims`
        and every process of the host (a restarted worker, the next board run, each `reviewing` comment)
        counts from it. Written back when it changed; an entry older than its bound by `SIGHT_KEEP` goes then,
        and so does anything that is not a sight (`_sight`: a time that is not a finite positive number is
        none). A file that cannot be opened, locked in time or read leaves the sights in memory (`unread`),
        and one that cannot be written keeps there what changed: those go into its next write."""
        fd = self._locked()
        if fd is None:
            yield self.unread
            return
        try:
            try:
                kept = json.loads(_read_sights(fd) or "{}")
            except ValueError:
                kept = {}
            except OSError:
                yield self.unread
                return
            kept = kept if isinstance(kept, dict) else {}
            before = json.dumps(kept, sort_keys=True)
            seen = {**json.loads(json.dumps(self.unread)), **kept}
            yield seen
            if json.dumps(seen, sort_keys=True) != before:
                wall = (self.clock or time.time)()
                fresh = {ref: e for ref, e in seen.items() if _sight(e) and wall - e["at"] <= e["bound"] + SIGHT_KEEP}
                try:
                    _write_sights(fd, json.dumps(fresh, sort_keys=True))
                except OSError:
                    self.unread.update({ref: e for ref, e in seen.items() if kept.get(ref) != e})
                else:
                    self.unread.clear()
        finally:
            os.close(fd)

    def renew(self, key: str, ttl: int = JOB_TTL) -> int:
        """0 renewed (its acquisition time kept) · 1 lost (the lease is gone, or another owner's) ·
        2 error (the namespace could not be read or written: the lease may still be ours until it
        expires)."""
        try:
            self.ensure_repo()
            ref, now = self._ref(key), int(time.time())
            cur = self._remote(ref)
            if cur is None:
                return ERROR
            if not cur:
                return HELD
            lease = self.lease_at(cur, ref)
            if lease is None:
                return ERROR
            if lease.get("owner") != self.owner:
                return HELD
            payload = lease_payload(key, self.owner, self.operator, self.project, ttl, now,
                                    extra={"acquired_at": lease.get("acquired_at", now)})
            return self._push_cas(ref, cur, self._build(payload))
        except (OSError, subprocess.SubprocessError):
            return ERROR

    def release(self, key: str, force: bool = False, expect: str | None = None, record: dict | None = None) -> bool:
        """Delete our own lease (`force`: whoever holds it, as the board does for a job it closes).
        `expect`: only while its ref still holds that oid (the lease a listing gave, not one written
        since); with `force` as well, whatever that commit holds, a lease or not, since the oid names it.
        `record`: the ref is not deleted but given a lease that has expired (`expires_at` 0) and carries
        `handed_over: record`, which the next acquisition of the key replaces and keeps (`replaced`). True
        when the ref was written (deleted, or given that lease)."""
        try:
            self.ensure_repo()
            ref = self._ref(key)
            cur = self.remote_oid(ref)
            if expect is not None and cur != expect:
                return False
            if force and expect is not None and cur and record is None:
                return not self.dry_run and self._git(
                    "push", f"--force-with-lease={ref}:{cur}", "origin", f":{ref}").returncode == 0
            lease = self.lease_at(cur, ref) if cur else None
            if lease and (force or lease.get("owner") == self.owner) and not self.dry_run:
                new = "" if record is None else self._build({**lease, "expires_at": 0, "handed_over": record})
                return self._git("push", f"--force-with-lease={ref}:{cur}", "origin", f"{new}:{ref}").returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
        return False

    def read(self, key: str) -> dict | None:
        try:
            self.ensure_repo()
            ref = self._ref(key)
            cur = self.remote_oid(ref)
            return self.lease_at(cur, ref) if cur else None
        except (OSError, subprocess.SubprocessError):
            return None

    def reachable(self) -> bool:
        """Whether the namespace can be read now (an unreadable namespace must never look like one
        without leases)."""
        try:
            self.ensure_repo()
            return self._git("ls-remote", "origin").returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def refs(self, prefix: str) -> dict[str, str]:
        """Key -> the oid of its ref, for the keys under a prefix that have one (expiry not checked: read
        each lease for that). Raises `subprocess.CalledProcessError` when the namespace cannot be listed:
        a listing that failed is never one without keys."""
        self.ensure_repo()
        out = self._git("ls-remote", "origin", f"{NS}/{prefix}*")
        if out.returncode != 0:
            raise subprocess.CalledProcessError(out.returncode, "git ls-remote", out.stdout, out.stderr)
        return {parts[1][len(NS) + 1:]: parts[0] for parts in (line.split() for line in out.stdout.splitlines())
                if len(parts) == 2}

    def live_keys(self, prefix: str) -> list[str]:
        """Keys under a prefix that have a ref (`refs`, which raises when the namespace cannot be listed)."""
        return list(self.refs(prefix))

    def operators(self) -> set[str]:
        """Every operator login a lease or author record of this project names: one listing, one
        fetch, one local read."""
        self.ensure_repo()
        prefix = f"{NS}/roadmap/{self.project}/"
        listed = self._git("ls-remote", "origin", f"{prefix}*")
        oids = [line.split()[0] for line in listed.stdout.splitlines() if len(line.split()) == 2]
        if not oids:
            return set()
        self._git("fetch", "-q", "--no-tags", "origin", f"+{prefix}*:{prefix}*")
        out = self._git("log", "--no-walk=unsorted", "--format=%B%x1e", "--stdin", stdin="\n".join(oids) + "\n")
        logins = set()
        for message in out.stdout.split("\x1e"):
            try:
                lease = json.loads(message.strip() or "{}")
            except ValueError:
                continue
            if isinstance(lease, dict) and lease.get("operator"):
                logins.add(str(lease["operator"]))
        return logins

    # -- authorship --
    def record_author(self, job_id: str, agent: str = "", model: str = "") -> int:
        return self.acquire(author_key(self.project, job_id), AUTHOR_TTL,
                            extra={"job": job_id, "agent": agent, "model": model})

    def recorded_authors(self, job_ids: list[str]) -> dict[str, dict]:
        """job id -> {operator, agent, model} from the author records."""
        out = {}
        for jid in job_ids:
            lease = self.read(author_key(self.project, jid))
            if lease and lease.get("operator"):
                out[jid] = {"operator": lease["operator"], "agent": lease.get("agent", ""), "model": lease.get("model", "")}
        return out


def lease_start() -> tuple[int, float]:
    """(the whole second of `time.time`, that moment on `time.monotonic`), read together ahead of the push
    that takes a lease: its lifetime counts from there on both clocks (`Heartbeat`'s `since` and
    `steady_since`; the time the acquisition writes into the lease is read after it, never earlier)."""
    wall, steady = time.time(), time.monotonic()
    return int(wall), steady - (wall - int(wall))


class LeaseLost(Exception):
    """A write refused because the lease that guards it is no longer this process's (`Heartbeat`)."""


class Heartbeat:
    """Holds a lease for the length of a `with` block: a daemon thread renews it every `every`
    seconds and records its loss, which is final: a renewal that finds the lease gone or another
    owner's, or an expiry that passes with no renewal succeeding (the namespace unreachable: anyone
    may take an expired lease). From then on `check()` raises LeaseLost, and so does every write of
    `gh` inside the block (`GH.fence`). A run that started unclaimed (`held=False`: its acquisition
    failed, and taking a lease is fail-open) tries to take the lease at every beat instead, and has
    lost it once another owner holds it. With no claims (a dry run) it guards nothing. `since`: when
    the lease was taken (read ahead of the push that took it), from which its first lifetime counts;
    the time the heartbeat is made when not given. A renewal's lifetime counts from the whole second
    read ahead of it (`beat`), which is never later than the time the renewal writes into the lease
    (`Claims.renew`: `int(time.time())`, read after it), so the fence closes no later than the lease
    it renewed runs out. The lifetime is measured on the steady clock as well (`steady`, from
    `steady_since`, the same moment as `since` on it, `lease_start`; else what is left of it by the wall
    clock when the heartbeat is made): the fence closes when either clock says the lease ran out, so a
    wall clock set back does not keep it open past the lease. `longest`: what an unclaimed run's attempt
    passes to `Claims.acquire`, the longest lease a holder of the key takes (`ttl` when 0), so that it never
    takes a lease it cannot read sooner than the acquisition it stands in for would."""

    def __init__(self, claims: Claims | None, key: str, ttl: int, every: float, *, held: bool = True, gh=None,
                 log=None, clock=None, since: float | None = None, steady=None, steady_since: float | None = None,
                 longest: int = 0):
        clock, steady = clock or time.time, steady or time.monotonic       # (the clocks `lease_start` reads)
        self.claims, self.key, self.ttl, self.every, self.longest = claims, key, ttl, every, longest
        self.gh, self.log, self.clock, self.steady = gh, log, clock, steady
        self.held = held and claims is not None
        self.expires = (clock() if since is None else since) + ttl if self.held else 0.0
        self.steady_expires = ((steady() + self.expires - clock() if steady_since is None else steady_since + ttl)
                               if self.held else 0.0)
        self.lost = ""
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self._fence = None

    def beat(self) -> None:
        """One renewal of the lease (an attempt to take it, while unclaimed)."""
        if self.lost or self.claims is None:
            return
        wall, steady = self.clock(), self.steady()
        start = int(wall)               # (the lease counts from a whole second: see the class docstring)
        status = (self.claims.renew(self.key, self.ttl) if self.held
                  else self.claims.acquire(self.key, self.ttl, longest=self.longest))
        if status == ACQUIRED:
            self.held, self.expires = True, start + self.ttl
            self.steady_expires = steady - (wall - start) + self.ttl
        elif status == HELD:
            self._lose("it is gone or another owner holds it" if self.held else "another owner holds it")
        else:
            self._expire()

    def check(self) -> None:
        """Raise LeaseLost once the lease is lost; an expiry passes at once, not at the next beat."""
        self._expire()
        if self.lost:
            raise LeaseLost(f"the lease {self.key} was lost: {self.lost}")

    def _expire(self) -> None:
        if not self.lost and self.held and (self.clock() >= self.expires or self.steady() >= self.steady_expires):
            self._lose("no renewal succeeded before it expired")

    def _lose(self, why: str) -> None:
        self.lost = why
        if self.log:
            self.log(f"lease {self.key} lost: {why}; nothing more is written for it")

    def _run(self) -> None:
        while not self.lost and not self.stop.wait(self.every):
            self.beat()

    def __enter__(self):
        if self.gh is not None:
            self._fence, self.gh.fence = getattr(self.gh, "fence", None), self.check
        if self.claims is not None:
            self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join()      # a renewal still under way could beat the release that follows to the ref
        if self.gh is not None:
            self.gh.fence = self._fence


def namespace_for(cfg, gh, operator: str) -> str:
    """The claims repository by TauCetiWorker's precedence (see the module docstring)."""
    if os.environ.get("CLAIM_REPO"):
        return os.environ["CLAIM_REPO"]
    shared = cfg.repositories.claims
    if shared:
        ok = gh.can_push(shared)
        if ok:
            return shared
        if ok is None:
            from .gh import GHError
            raise GHError(f"could not verify push access to the claims namespace {shared} (GitHub did not answer "
                          "the probe); try again when it does, rather than falling back to leases in a fork")
    return f"{operator}/{cfg.repositories.packages_repo().split('/', 1)[1]}"


def fallback_problem(cfg, ns: str) -> str:
    """'' unless `ns` is the operator's fork standing in for a configured shared namespace this account
    cannot push to: then why that fails. Leases there are invisible to every other operator's workers
    and to `board sync`, so two operators run the same job. `CLAIM_REPO` names a namespace on purpose."""
    shared = cfg.repositories.claims
    if not shared or ns == shared or os.environ.get("CLAIM_REPO"):
        return ""
    return (f"this account cannot push to the claims namespace {shared}, so its leases would go to {ns}, where "
            "no other operator's workers and no `board sync` see them")


def open_claims(cfg, gh, operator: str, worker_id: str, dry_run: bool = False) -> Claims:
    repo = namespace_for(cfg, gh, operator)
    gitdir = cfg.state_dir() / "claims" / (repo.replace("/", "__") + ".git")
    return Claims(repo=repo, gitdir=gitdir, owner=f"{operator}/{worker_id}", operator=operator,
                  project=cfg.project.name, dry_run=dry_run)
