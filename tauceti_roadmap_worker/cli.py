"""tauceti-roadmap: the command line.

    tauceti-roadmap --conf <toml path or https URL> doctor
    tauceti-roadmap targets list | file --statement ... --why ...
    tauceti-roadmap work --worker-id ID [--only kind,...] [--agent codex|claude] [--loop]
    tauceti-roadmap tail --worker-id ID [--job JOB]      follow a worker's rounds and its agent's output
    tauceti-roadmap status [--all]                       the board's jobs by state, ages and claimants
    tauceti-roadmap roadmaps refresh | list | grep <regex> | show <Name> [--file F] | resolve <README.md>
    tauceti-roadmap roadmaps overlaps [<Name> | <README.md>] [--pr N]
    tauceti-roadmap roadmaps dependency-labels [--label NAME] [--approval-label NAME] [--yes]
    tauceti-roadmap roadmaps stale-imports [--pr N]       imports the library pins of each merge lack
    tauceti-roadmap usage [--worker-id ID] [--by lane|kind|job|agent|model|worker|day|label] [--since DATE]
    tauceti-roadmap gate <worktree> <Name> [--base origin/main] [--json] [--out FILE]
    tauceti-roadmap gate --depcheck <README.md> --name <Name> [--order FILE] [--movable]
    tauceti-roadmap gate --candidate <folder | README.md> --only <Name> [--order FILE]
    tauceti-roadmap gate --sections <README.md> --name <Name> [--content DIR] [--base REF]
    tauceti-roadmap signs <README.md> [--names FILE] [--own NAME]   citations of other roadmaps the reader drops
    tauceti-roadmap fingerprints --pr N [--json] | --prs N,M,... [--json]   the fingerprint-change check of PRs
    tauceti-roadmap fingerprints --pr N --template FILE                       a kinds file to fill, one entry a change
    tauceti-roadmap fingerprints --pr N --kinds FILE [--note TEXT] [--roadmap-entries [NAMES]] [--partial] [--yes]
    tauceti-roadmap merge-order [--list] [--pr N]
    tauceti-roadmap targets import-intentions [--limit N] [--number N] [--yes]
    tauceti-roadmap sources check <sources.toml> | classify <url> | request <needs-references.toml> --job ID
    tauceti-roadmap sources fetch <DOI | arXiv id | URL | "Authors, Title, Year"> [--manifest sources.toml] [--id KEY]
    tauceti-roadmap sources cache <sources.toml> | ocr <file.pdf>
    tauceti-roadmap board intake [--pr N] | references | sync [--prune-order | --reviews-only [--pr N] [--wait-lock S]] | stale [--release]   (board bot / maintainer; --yes to write)
    tauceti-roadmap board errata seed [--limit N] [--yes]
    tauceti-roadmap board import-explorer --from <explorer checkout> [--kinds package,design,target] [--names A,B] [--yes]
    tauceti-roadmap targets file-many --from <targets.toml | targets.jsonl> [--yes]

Every GitHub write honours --dry-run. `gate` exits 1 when any gate fails: call it directly, never
through a pipe that would hide its exit status (use --out to keep a copy of the result).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import (
    __version__,
    board,
    boardpr,
    build,
    citereader,
    claims,
    config,
    depgraph,
    errata,
    explorer,
    fetcher,
    filers,
    gates,
    gitops,
    mergeorder,
    openroadmaps,
    overlaps,
    paths,
    prbatch,
    prompts,
    references,
    reports,
    sections,
    sources,
    watch, throttle
)
from . import targets as target_files
from . import usage as usage_mod
from .board import KINDS, Board
from .gh import GH, GHError, GHHalt, GHRateLimited, Identity

OK, WARN, FAIL = "ok", "warn", "FAIL"


def _load(args) -> config.Config:
    try:
        cfg = config.load(args.conf, overlay=getattr(args, "overlay", None))
    except config.ConfigError as exc:
        raise SystemExit(f"configuration: {exc}") from exc
    GH.throttle = throttle.for_config(cfg)      # every GH in this process shares the host's write throttle
    GH.cache_dir = cfg.state_dir() / "gh-cache"  # conditional GETs: unchanged pages cost no quota (2026-11-05)
    return cfg


def _identity_writer(cfg, gh, command: str, bucket: str) -> GH | None:
    """A `GH` that writes under the second identity whose token `command` prints, with the write budget
    `bucket` of its own (`throttle.for_identity`); None without a command, and in a dry run (which writes
    nothing)."""
    if not command or gh.dry_run:
        return None
    writer = GH(token_command=command)
    writer.throttle = throttle.for_identity(cfg, bucket)    # its own budget: GitHub counts each identity apart
    writer.cache_dir = None                                 # it writes only: nothing to cache
    return writer


def _board(cfg, gh) -> Board:
    """The board as `gh` reads it, keeping its own books under the host's second identity when
    `[worker] board_token_command` names one (never in a dry run, which writes nothing)."""
    writer = _identity_writer(cfg, gh, cfg.worker.board_token_command, "board")
    return Board(cfg, gh, writer) if writer else Board(cfg, gh)


def _review_identity(cfg, gh, board: Board | None = None) -> Identity | None:
    """The identity the worker's own writes on roadmap pull requests go out under (`gh.pr_writer`) when
    `[worker] review_token_command` names one and `[roadmap] review_bot_logins` lists the logins its
    comments are recognised by (without them they would read as another party's); None otherwise, and in a
    dry run: the operator writes them. It writes only while its token writes as one of those logins
    (`Identity.check`). A command equal to `board_token_command` shares the writer of `board` (the board's
    identity): one token, one bucket and one pause for the one App behind both."""
    command = cfg.worker.review_token_command
    if command and board is not None and board.writer is not board.gh and command == cfg.worker.board_token_command:
        writer = board.writer
    else:
        writer = _identity_writer(cfg, gh, command, "review")
    if not writer or not cfg.roadmap.review_bot_logins:
        return None
    return Identity(gh, writer, logins=config.review_identities(cfg), name="review identity")


def throttle_cmd(args) -> int:
    """Take one of the host's GitHub content-write slots (waiting for it), for scripts that write with
    `gh` themselves; prints the seconds waited."""
    cfg = _load(args)
    t = throttle.for_config(cfg)
    print(f"{t.wait():.1f}" if t else "0.0")
    return 0


def _local_conf(args, cfg: config.Config) -> str:
    """A path children (agents calling `gate`) can use: the saved copy when --conf was a URL."""
    if cfg.path.startswith("https://"):
        return str(cfg.state_dir() / "tauceti-roadmap.toml")
    return str(Path(cfg.path).resolve()) if cfg.path else ""


def _overflow(text: str) -> dict[str, int]:
    """`work --overflow`: `kind=minutes[,kind=minutes]` as {kind: minutes}; exits on a kind the board does
    not have or a wait that is not a positive number of minutes."""
    out: dict[str, int] = {}
    for item in (x.strip() for x in (text or "").split(",")):
        if not item:
            continue
        kind, _, minutes = item.partition("=")
        kind = kind.strip()
        if kind not in KINDS:
            raise SystemExit(f"--overflow: unknown kind {kind!r} (kinds: {', '.join(KINDS)})")
        if not minutes.strip().isdigit() or int(minutes) <= 0:
            raise SystemExit(f"--overflow: {item!r} must be <kind>=<minutes>, the minutes a positive number")
        out[kind] = int(minutes)
    return out


# --- doctor ---------------------------------------------------------------------------------------

def _tool_version(cmd: str) -> str:
    try:
        out = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=30)
        return (out.stdout or out.stderr).strip().splitlines()[0][:80] if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return ""


def free_space_row(state: Path, floor: float | None = None) -> tuple[str, str, str] | None:
    """The doctor's line on free space where the state directory lives, against `floor` (`[worker]
    min_free_gb`, default 20 GB), below which the lanes that build the roadmap stop: a warning below 40 GB,
    or below the floor when that is higher."""
    from .lanes.base import MIN_FREE_GB_BUILD, MIN_FREE_GB_WARN, free_gb
    floor = MIN_FREE_GB_BUILD if floor is None else floor
    free = free_gb(state)
    if free is None:
        return None
    stop = f"the build lanes (port, red team, red-team fix, gate, pull-request review) stop below {floor:g} GB"
    warn = max(MIN_FREE_GB_WARN, floor)
    if free >= warn:
        return OK, "free space", f"{free:.0f} GB free on the state directory's disk ({stop})"
    return WARN, "free space", f"{free:.0f} GB free on the state directory's disk (below {warn:g} GB; {stop})"


def claims_row(cfg: config.Config, ns: str) -> tuple[str, str, str]:
    """The doctor's line on the claims namespace: FAIL when the configured shared one is not writable,
    since `work` then refuses to start."""
    if why := claims.fallback_problem(cfg, ns):
        return FAIL, "claims namespace", f"{why}; `work` refuses to start without --private-claims"
    if cfg.repositories.claims and ns == cfg.repositories.claims:
        return OK, "claims namespace", ns
    return WARN, "claims namespace", f"{ns} (de-duplication covers only the workers that use it)"


def board_labels_row(repo: str, permissions: dict) -> tuple[str, str, str]:
    """The doctor's line on the board's state labels, which need triage."""
    if any(permissions.get(p) for p in ("triage", "push", "maintain", "admin")):
        return OK, "board labels", f"{repo}: this login sets state labels"
    return WARN, "board labels", (f"{repo}: this login cannot set state labels; its claims, parks and releases "
                                  "reach the board only when `board sync` mirrors them")


def review_identity_row(cfg: config.Config, gh) -> tuple[str, str, str] | None:
    """The doctor's line on the review identity (`[worker] review_token_command`, used only while `[roadmap]
    review_bot_logins` lists a login: the configuration's warning says so otherwise): the login its token
    writes as, a warning when the list does not name it or it cannot be told (the operator then writes
    everything), or when the token cannot read the roadmap repository (its writes would fail there)."""
    identity = _review_identity(cfg, gh)
    if identity is None:
        return None
    why = identity.check()
    if why:
        return WARN, "review identity", why
    repo = cfg.repositories.content
    try:
        identity.writer.api(f"repos/{repo}")
    except (GHError, GHHalt, GHRateLimited) as exc:
        return WARN, "review identity", (f"writes as {identity.writer.viewer()}, but its token cannot read {repo} "
                                         f"({(str(exc).splitlines() or [''])[0][:160]}): install the App there")
    return OK, "review identity", f"writes as {identity.writer.viewer()} on {repo}"


def doctor(args) -> int:
    rows: list[tuple[str, str, str]] = []
    add = rows.append
    add((OK if sys.version_info >= (3, 12) else FAIL, "python", sys.version.split()[0]))
    try:
        cfg = config.load(args.conf, overlay=getattr(args, "overlay", None))
        add((OK, "configuration", cfg.path))
        if cfg.overlay_path:
            add((OK, "overlay", f"{cfg.overlay_path} sets {', '.join(cfg.overlaid) or 'nothing'}"))
        for w in cfg.warnings:
            add((WARN, "configuration", w))
    except config.ConfigError as exc:
        add((FAIL, "configuration", str(exc)))
        cfg = None
    for tool, needed in (("git", True), ("gh", True), ("uv", False)):
        version = _tool_version(tool)
        add((OK if version else (FAIL if needed else WARN), tool, version or "not found"))
    agents_found = []
    for agent in ("codex", "claude"):
        version = _tool_version(agent)
        if version:
            agents_found.append(agent)
        add((OK if version else WARN, agent, version or "not installed (lanes cannot use this agent)"))
    if not agents_found:
        add((FAIL, "agents", "neither codex nor claude is installed"))
    if cfg and cfg.agents.default not in agents_found:
        add((WARN, "agents.default", f"{cfg.agents.default} is not installed here; pass --agent"))
    if cfg:
        rows += review_model_rows(cfg, agents_found)
    if cfg and (cfg.gates.build or cfg.gates.elaborate):
        lake = shutil.which("lake")
        add((OK if lake else WARN, "lake", lake or "not found: package elaboration and the port/fix/gate builds are unavailable"))
    gh = GH()
    login = ""
    if shutil.which("gh"):
        ok, line = gh.auth_status()
        add((OK if ok else FAIL, "gh auth", line or "not logged in (run gh auth login)"))
        if ok:
            try:
                login = gh.login()
                add((OK, "github login", login))
            except GHError as exc:
                add((FAIL, "github login", str(exc)))
    if cfg and login:
        r = cfg.repositories
        for label, repo in (("content", r.content), ("board", r.board_repo()), ("packages", r.packages_repo()),
                            ("library", r.library)):
            try:
                data = gh.api(f"repos/{repo}")
                add((OK, f"repository {label}", f"{repo} (push: {data.get('permissions', {}).get('push', False)})"))
                if label == "board":
                    add(board_labels_row(repo, data.get("permissions") or {}))
            except GHError as exc:
                add((FAIL, f"repository {label}", f"{repo}: {exc}"))
        add(claims_row(cfg, claims.namespace_for(cfg, gh, login)))
        row = review_identity_row(cfg, gh)
        if row:
            add(row)
        if cfg.roadmap.merge_order_repo != "local":
            repo = r.packages_repo() if cfg.roadmap.merge_order_repo == "packages" else r.content
            try:
                order = depgraph.read_order(gh.raw_file(repo, cfg.roadmap.merge_order_file))
                add((OK, "merge order", f"{repo}:{cfg.roadmap.merge_order_file} ({len(order)} roadmaps)"))
            except GHError:
                add((WARN, "merge order", f"{repo}:{cfg.roadmap.merge_order_file} not found (dependency checks are skipped)"))
    if cfg:
        state = cfg.state_dir()
        try:
            state.mkdir(parents=True, exist_ok=True)
            probe = state / ".doctor"
            probe.write_text("ok")
            probe.unlink()
            add((OK, "state directory", str(state)))
        except OSError as exc:
            add((FAIL, "state directory", f"{state}: {exc}"))
        row = free_space_row(state, cfg.worker.min_free_gb)
        if row:
            add(row)
        cache = sources.cache_root(state)
        inside = sources.enclosing_checkout(cache)
        add((FAIL, "sources cache", (f"{cache} is inside the git checkout {inside}: sources never enter a repository "
                                     "(set TAUCETI_PROJECT_STATE or XDG_STATE_HOME outside it)")) if inside
            else (OK, "sources cache", f"{cache} (outside every repository)"))
        dummy, mode = {}, config.gap_mode(cfg)
        for lane in prompts.BRIEFS:
            dummy |= {k: "x" for k in prompts.placeholders(lane, mode=mode)}
        try:
            for lane in prompts.BRIEFS:
                prompts.render(lane, dummy, mode=mode)
            add((OK, "prompts", f"{len(prompts.BRIEFS)} briefs render ({paths.PROMPTS})"))
        except prompts.PromptError as exc:
            add((FAIL, "prompts", str(exc)))
        reason = sources.ocr_status()
        if cfg.sources.ocr:
            add((OK if not reason else WARN, "ocr", "RapidOCR available" if not reason else reason))
        else:
            add((OK, "ocr", "off ([sources] ocr = false): image-only scans keep their text layer only"))
        pdf = shutil.which("pdftotext")
        add((OK, "pdf text", pdf) if pdf else (WARN, "pdf text", "pdftotext not found: install poppler-utils, "
                                                                  "or the `pdf` extra for a slower fallback"))
        gs = shutil.which("gs")
        add((OK, "ghostscript", gs) if gs else (WARN, "ghostscript", (
            "gs not found: PostScript sources (.ps, .ps.gz) and PDFs whose text layer is glyph names cannot be "
            "read; see docs/SOURCES.md")))
        rows += _sandbox_rows(cfg)
    width = max(len(r[1]) for r in rows)
    for status, item, detail in rows:
        print(f"{status:<4}  {item:<{width}}  {detail}")
    return 1 if any(r[0] == FAIL for r in rows) else 0


def review_model_rows(cfg: config.Config, installed: list[str]) -> list[tuple[str, str, str]]:
    """Whether this host can run the models reviews and red-team passes are pinned to."""
    rows = []
    for kind in ("review", "redteam"):
        pins = cfg.lane_models(kind)
        if kind == "redteam":
            pins = {**pins, **{p.agent: p.model for p in cfg.redteam.passes if p.model}}
        if not pins:
            continue
        named = " or ".join(f"{m} ({a})" for a, m in pins.items())
        usable = [f"{m} ({a})" for a, m in pins.items() if a in installed]
        rows.append((OK, f"{kind} models", ", ".join(usable) + f" (pinned: {named})") if usable else
                    (WARN, f"{kind} models", (f"pinned to {named}, and neither agent is installed: this host takes "
                                              f"no {kind} jobs")))
    return rows


SANDBOX_GUARANTEES = {
    "off": "agents run unconfined, as this user with its home directory, files and credentials",
    "proxy": "agents' HTTP(S) goes through the logging proxy (a program that ignores the proxy variables goes "
             "direct); no filesystem or credential isolation",
    "netjail": "agents reach the network only through the logging proxy; no filesystem or credential isolation",
}


def _sandbox_rows(cfg: config.Config) -> list[tuple[str, str, str]]:
    from .agents import netjail_usable, proxy_listening
    s = cfg.sandbox
    rows = [(OK, "sandbox", f"{s.profile}: {SANDBOX_GUARANTEES[s.profile]}")]
    if s.profile in ("proxy", "netjail"):
        rows.append((OK, "proxy", s.proxy_url) if proxy_listening(s.proxy_url) else
                    (FAIL, "proxy", f"{s.proxy_url} is not listening (start sandbox/allowproxy.py); workers will "
                                    "not start an agent"))
    if s.profile == "netjail":
        rows.append((OK, "netjail", s.netjail) if netjail_usable(s.netjail) else
                    (FAIL, "netjail", (f"{s.netjail} cannot start a jail here" if s.netjail else
                                       "[sandbox] netjail is not set") + "; workers will not start an agent"))
    return rows


# --- targets --------------------------------------------------------------------------------------

def _check_filer(ctx) -> None:
    """Refuse to file targets for a login that may not file them (warn when that is unknown)."""
    ok, note = filers.allowed(ctx, ctx.operator)
    if ok is False:
        raise SystemExit(note)
    if ok is None:
        print(f"warning: cannot tell whether @{ctx.operator} may file targets ({note}); `board sync` decides",
              file=sys.stderr)


def targets(args) -> int:
    cfg = _load(args)
    if args.action == "import-intentions":
        from .intentions import import_intentions
        ctx = _bot_context(args, cfg, args.dry_run or not args.yes)
        for line in import_intentions(ctx, yes=args.yes and not args.dry_run, limit=args.limit, number=args.number):
            print(line)
        return 0
    gh = GH(dry_run=args.dry_run)
    b = _board(cfg, gh)
    if args.action == "list":
        for job in b.list_jobs(("available", "claimed", "submitted", "needs-references", "blocked"), ("target", "design")):
            print(f"#{job.number:<6} {job.id:<40} {job.state}")
        repo = cfg.repositories.board_repo()
        raw = gh.api(f"repos/{repo}/issues?labels={cfg.board.namespace_label},kind:target&state=open&per_page=100", paginate=True)
        for issue in raw:
            if "tauceti-roadmap-job" not in (issue.get("body") or ""):
                print(f"#{issue['number']:<6} (filed, awaiting `board sync`)  {issue['title'][:70]}")
        if cfg.board.intentions:
            intents = gh.api(f"repos/{cfg.repositories.content}/issues?labels=intention&state=open&per_page=100", paginate=True)
            for issue in intents:
                print(f"intention {cfg.repositories.content}#{issue['number']}: {issue['title'][:70]}")
        return 0
    if args.action in ("file", "file-many"):
        _check_filer(_bot_context(args, cfg, True))
    if args.action == "file-many":
        if not args.source:
            raise SystemExit("targets file-many needs --from <targets.toml | targets.jsonl>")
        ctx = _bot_context(args, cfg, args.dry_run or not args.yes)
        for line in target_files.file_many(ctx, target_files.read_list(Path(args.source)), yes=args.yes and not args.dry_run):
            print(line)
        return 0
    if not args.statement or not args.why:
        raise SystemExit("targets file needs --statement and --why")
    fields = {k: getattr(args, k) for k in target_files.FIELDS}
    payload = target_files.issue_payload(cfg, fields)
    refused = target_files.too_long(target_files.target_name(fields), payload)
    if refused:                  # as `file-many` refuses it: `board sync` could not take it in
        print(refused)
        return 0
    created = gh.write("POST", f"repos/{cfg.repositories.board_repo()}/issues", payload)
    print(created["html_url"] if created else "(dry run)")
    return 0


# --- work -----------------------------------------------------------------------------------------

def _stop(signum, frame):
    raise SystemExit(128 + signum)


def work(args) -> int:
    from .agents import SandboxUnavailable, sandbox_problem
    from .lanes import Context, LaneResult
    from .mergeorder import _order
    from .worker import (
        EX_HALTED,
        WorkerBusy,
        halt_path,
        halt_record,
        hold_worker_dir,
        prune_job_dirs,
        record_halt,
        release_leftovers,
        sweep_worktrees,
        work_loop,
        work_once,
    )
    cfg = _load(args)
    sandbox = "" if args.dry_run else sandbox_problem(cfg.sandbox.profile, cfg.sandbox.proxy_url, cfg.sandbox.netjail)
    if sandbox:
        raise SystemExit(f"sandbox: {sandbox}; no agent runs without it (`tauceti-roadmap doctor` checks it)")
    gh = GH(dry_run=args.dry_run)
    operator, last = "", None
    for delay in (0, *config.RETRY_DELAYS):        # a network blip at startup must not stop a worker
        if delay:
            time.sleep(delay)
        try:
            operator = gh.login()
            break
        except GHHalt as exc:
            raise SystemExit(f"gh: GitHub refused the account: {exc}") from exc
        except (GHError, GHRateLimited) as exc:
            last = exc
    if not operator:
        raise SystemExit(f"gh: {last} (run gh auth login)")
    for warning in cfg.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    only = tuple(k.strip() for k in args.only.split(",") if k.strip()) if args.only else None
    unknown = [k for k in only or () if k not in KINDS]
    if unknown:
        raise SystemExit(f"--only: unknown kind(s) {', '.join(unknown)} (kinds: {', '.join(KINDS)})")
    overflow = _overflow(getattr(args, "overflow", ""))
    agent = args.agent or cfg.agents.default
    model = args.model or cfg.model_for(agent)
    cl = claims.open_claims(cfg, gh, operator, paths.sanitize_worker_id(args.worker_id), dry_run=args.dry_run)
    if (why := claims.fallback_problem(cfg, cl.repo)) and not args.private_claims:
        why += ("; ask the maintainer for push access, or pass --private-claims (or set CLAIM_REPO) to work with "
                "private leases on purpose")
        if not args.dry_run:
            raise SystemExit(f"claims: {why}")
        print(f"warning: claims: {why}", file=sys.stderr)
    b = _board(cfg, gh)
    ctx = Context(cfg=cfg, gh=gh, board=b, claims=cl, worker_id=paths.sanitize_worker_id(args.worker_id),
                  operator=operator, agent=agent, model=model, conf=_local_conf(args, cfg), dry_run=args.dry_run,
                  agent_fixed=bool(args.agent), model_fixed=bool(args.model), overflow=overflow,
                  review_identity=_review_identity(cfg, gh, b))
    try:
        held = hold_worker_dir(ctx.wdir)
    except WorkerBusy as exc:
        raise SystemExit(str(exc)) from None
    with held:
        log = watch.round_logger(ctx.wdir)
        if ctx.review_identity is not None:
            ctx.review_identity.say = log           # what it does not write is said once, in the round log
        b.identity.say = log
        started = build.build_id()
        build.snapshot(ctx.wdir, started)
        log(f"worker {ctx.worker_id} as @{operator}, {agent} ({model}), claims in {cl.repo}, state {ctx.wdir}, "
            f"build {started}")
        prune_job_dirs(ctx, log, keep=(getattr(args, "job", "") or "",))
        if args.loop and args.status_file:
            raise SystemExit("--status-file describes one round; it does not go with --loop")
        began = dt.datetime.now(dt.UTC)
        if halt := halt_record(ctx):
            print(f"halted at {halt.get('at', '')}: {halt.get('detail', '')}; look at the account, then delete "
                  f"{halt_path(ctx)}", file=sys.stderr)
            return round_end(args, ctx, LaneResult("", "halted", halt.get("detail", "")), began)
        try:
            release_leftovers(ctx, log)
        except GHHalt as exc:
            record_halt(ctx, str(exc))
            return round_end(args, ctx, LaneResult("", "halted", str(exc)), began)
        except GHRateLimited as exc:
            log(f"GitHub is rate limited at startup: {exc}")
            return round_end(args, ctx, LaneResult("", "github-limited", str(exc)), began)
        sweep_worktrees(ctx, log)
        # A stop signal (systemd, kill, a container stop) ends the round like Ctrl-C: the job is released.
        signal.signal(signal.SIGTERM, _stop)
        if args.loop:
            try:
                overlay = getattr(args, "overlay", None)
                ended = work_loop(ctx, only, lambda: _order(ctx), log=log, build=started,
                                  conf=lambda: config.fingerprint(args.conf, overlay),
                                  conf_started=config.fingerprint(args.conf, overlay))
            except KeyboardInterrupt:
                return 130
            except SandboxUnavailable as exc:
                log(f"{exc}: the worker stops")
                raise
            return EX_HALTED if ended == "halted" else 0
        try:
            result = work_once(ctx, only, job_id=args.job or "", order=_order(ctx), log=log)
        except GHHalt as exc:
            result = LaneResult("", "halted", str(exc))
        except GHRateLimited as exc:
            result = LaneResult("", "github-limited", str(exc), retry_at=dt.datetime.fromtimestamp(exc.until, dt.UTC))
        except KeyboardInterrupt:
            result = LaneResult("", "interrupted", "KeyboardInterrupt")
        if result.status == "halted":
            record_halt(ctx, result.detail)
        print(f"{result.job or '-'} {result.describe()}" + (f" {result.url}" if result.url else ""))
        return round_end(args, ctx, result, began)


# The exit status of a one-shot `work` round, by outcome; anything else (failed, setup-failed) is 1. A
# supervisor that starts one round at a time tells waiting from failing without reading the log.
# 75-78 are TauCetiWorker's codes for no progress, an admission wait, a GitHub wait and a halt.
ROUND_EXIT = {"submitted": 0, "needs-references": 0, "blocked": 0, "moot": 0, "dry-run": 0, "idle": 75, "skipped": 75,
              "taken": 75, "limited": 76, "github-limited": 77, "halted": 78, "interrupted": 130}


def round_end(args, ctx, result, began: dt.datetime) -> int:
    """The round's exit status; with `--status-file`, also its outcome as JSON, replaced atomically."""
    code = ROUND_EXIT.get(result.status, 1)
    if getattr(args, "status_file", ""):
        write_round_status(Path(args.status_file), ctx, result, began, code)
    return code


def write_round_status(path: Path, ctx, result, began: dt.datetime, code: int) -> None:
    rows = usage_mod.summarize(usage_mod.load(ctx.state, ctx.worker_id), by="worker",
                               since=f"{began:%Y-%m-%dT%H:%M:%SZ}")
    spent = {k: v for k, v in rows[0].items() if k != "worker"} if rows else {}
    data = {"job": result.job, "stage": board.stage_of(result.job) if result.job else "", "status": result.status,
            "detail": result.detail, "url": result.url, "agent": result.agent, "exit": code,
            "retry_at": f"{result.retry_at:%Y-%m-%dT%H:%M:%SZ}" if result.retry_at else None,
            "worked_seconds": round(result.worked), "started_at": f"{began:%Y-%m-%dT%H:%M:%SZ}",
            "ended_at": f"{dt.datetime.now(dt.UTC):%Y-%m-%dT%H:%M:%SZ}", "usage": spent}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        print(f"warning: --status-file {path}: {exc}", file=sys.stderr)


# --- gate -----------------------------------------------------------------------------------------

def _order_for_gate(cfg: config.Config, explicit: str) -> list[str] | None:
    if explicit:
        return depgraph.read_order(Path(explicit).read_text(encoding="utf-8"))
    if cfg.roadmap.merge_order_repo == "local":
        path = cfg.state_dir() / cfg.roadmap.merge_order_file
        return depgraph.read_order(path.read_text(encoding="utf-8")) if path.is_file() else None
    repo = cfg.repositories.packages_repo() if cfg.roadmap.merge_order_repo == "packages" else cfg.repositories.content
    try:
        return depgraph.read_order(GH().raw_file(repo, cfg.roadmap.merge_order_file))
    except GHError:
        return None


def candidate_readme(path: Path) -> Path:
    """The README a `--candidate` path names: the file itself, or README.md (else design/README.md)
    in the folder."""
    if path.is_dir():
        return next((p for p in (path / "README.md", path / "design" / "README.md") if p.is_file()), path / "README.md")
    return path


def depcheck_lines(name: str, readme: str, siblings: dict[str, str], order: list[str], main_extended: set[str],
                   candidate: bool = False, movable: bool = False,
                   merged: set[str] = frozenset(), open_readmes=(), pull_request: int = 0) -> tuple[list[str], list[str]]:
    """(the lines to print, the problems) of the dependency check of one roadmap. A candidate that the
    merge order does not list yet (a design) is placed right after its last supplier for the check:
    the intake inserts it there when its design is accepted, so its absence is not a problem.
    `movable` (the agents' check): a roadmap the order lists above one of its suppliers is checked as
    moved right after the last of them, as the worker moves it when it submits, unless that would put
    one of its consumers before it (then the UPWARD line stands, with why). `merged`: the roadmaps on
    the content repository's main, suppliers available to all, never upward (`depgraph.check_order`),
    and a roadmap among them is never moved or placed. `open_readmes` (`overlaps.readmes`): the roadmaps
    on main and at the heads of the open pull requests, for the cycles through other open pull requests
    (`depgraph.open_cycles`; `pull_request` is the one that carries this roadmap, 0 if unknown)."""
    readmes = {**siblings, name: readme}
    edges = depgraph.supplier_edges(readmes, set(order) | {name}, main_extended)
    lines = []
    if movable and name in order and name not in merged:
        try:
            text, note = depgraph.repair_edge("\n".join(order) + "\n", name, set(edges.get(name, {})), edges, merged)
        except depgraph.OrderCycle as exc:
            lines.append(f"not movable: {exc}")
        else:
            if note:
                order = depgraph.read_order(text)
                lines.append(f"moved: {note}; checked as moved (the worker moves it there when it submits)")
    if candidate and name not in order and name not in merged:
        consumers = {c for c, sup in edges.items() if name in sup and c not in merged}
        try:
            text, notes = depgraph.place_in_order("\n".join(order) + "\n", name, set(edges.get(name, {})) - set(merged),
                                                  consumers)
        except depgraph.OrderCycle as exc:
            problem = f"CYCLE: {exc}"
            return [problem, f"depcheck: {len(readmes)} roadmaps, 1 problem(s)"], [problem]
        order = depgraph.read_order(text)
        after = order[order.index(name) - 1] if order.index(name) else "the start"
        lines.append(f"candidate: {name} is not in the merge order yet; checked as if placed after {after} (the intake "
                     "inserts it when its design is accepted)")
        lines += [f"note: {n}" for n in notes]
    problems = depgraph.check_order(edges, order, only={name}, merged=merged)
    if open_readmes:
        problems += depgraph.open_cycles(name, readme, open_readmes, merged, pull_request, main_extended)
    lines += problems
    lines.append(f"depcheck: {len(readmes)} roadmaps, {sum(len(v) for v in edges.values())} edges, {len(problems)} problem(s)")
    return lines, problems


def gate(args) -> int:
    from .lanes.base import dropped_names, sibling_readmes
    cfg = _load(args)
    # The open pull requests' READMEs, from the host's index and mirror as they stand (no GitHub read):
    # none when the host has no index, and then no cycle through them is looked for, and a citation of a
    # roadmap one of them adds is not read against its head but unresolved.
    index = openroadmaps.load(cfg.state_dir()) if cfg.gates.require_depcheck else {}

    def suppliers(order) -> dict:
        """The roadmaps open pull requests other than `--pr` add (`overlaps.added_suppliers`), one the
        pool's own pull request adds at that one (`mergeorder.pool_adders`, from the host's last listing
        and `order`, the merge order), for the section check; none when the mirror cannot be read."""
        from .lanes.base import cached_prs, pool_logins
        if not index:
            return {}
        try:
            state = cfg.state_dir()
            ours = mergeorder.pool_adders(cached_prs(state), index, pool_logins(cfg), order,
                                          mergeorder.dropped_numbers(state))
            return overlaps.added_suppliers(state, index, skip=args.pr, ours=ours)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            return {}
    if args.sections:
        if not args.name:
            raise SystemExit("gate --sections needs --name")
        check = sections.check_readme(Path(args.sections), args.name, Path(args.content or "."),
                                      cfg.roadmap.active_dir, base=args.base,
                                      # (the merge order only when given: this command reads nothing from GitHub)
                                      suppliers=suppliers(_order_for_gate(cfg, args.order) if args.order else []),
                                      completed_dir=cfg.roadmap.completed_dir)
        for line in sections.report_lines(check):
            print(line)
        return 0 if check.ok else 1
    siblings = sibling_readmes(cfg.state_dir(), cfg.roadmap.active_dir)
    order = _order_for_gate(cfg, args.order)
    try:
        open_readmes = overlaps.readmes(cfg.state_dir(), index) if index else []
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        open_readmes = []
    if args.depcheck or args.candidate:
        if not args.name:
            raise SystemExit("gate --depcheck / --candidate needs --name (or --only)")
        if order is None:
            print("depcheck: no merge-order file; nothing to check")
            return 0
        readme = candidate_readme(Path(args.candidate)) if args.candidate else Path(args.depcheck)
        merged = (gates.merged_roadmaps(Path(args.content), cfg.roadmap.active_dir, cfg.roadmap.completed_dir,
                                        cfg.project.branch) if args.content else set())
        lines, problems = depcheck_lines(args.name, readme.read_text(encoding="utf-8"), siblings, order,
                                         set(cfg.roadmap.main_extended), candidate=bool(args.candidate),
                                         movable=args.movable, merged=merged, open_readmes=open_readmes,
                                         pull_request=args.pr)
        for line in lines:
            print(line)
        return 1 if problems else 0
    if not args.worktree or not args.name_pos:
        raise SystemExit("usage: gate <worktree> <Name> [--base REF] | gate --depcheck README --name Name")
    # The roadmaps on the content repository's main, as the lanes read them: the worktree's own
    # origin/<branch> (a worktree of the content checkout), else the checkout --content names.
    merged = gates.merged_roadmaps(Path(args.content or args.worktree), cfg.roadmap.active_dir,
                                   cfg.roadmap.completed_dir, cfg.project.branch)
    opts = gates.GateOptions.from_config(cfg, order=order, siblings=siblings, dropped=dropped_names(cfg), merged=merged,
                                         open_readmes=open_readmes, pull_request=args.pr,
                                         open_suppliers=suppliers(order))
    opts.folder = args.folder
    if args.supplier_gaps:
        opts.supplier_gaps = args.supplier_gaps
    strays: list[str] = []
    if args.round_head and args.base and opts.supplier_gaps != "add":
        from .lanes import gate as gate_lane       # here: the lanes import the board and the agents
        own = f"{cfg.roadmap.active_dir.strip('/')}/{(args.folder or args.name_pos).strip('/')}"
        carried = gate_lane.carried_patterns(cfg, Path(args.worktree), args.round_head, own, args.base)
        opts.outside_folder_allow.extend(carried)
        strays = gate_lane.round_stray_hits(Path(args.worktree), args.round_head, own, carried)
    result = gates.run_gate(Path(args.worktree), args.name_pos, opts, base=args.base,
                            build_cmd=cfg.gates.build if args.build else "")
    if strays:            # (first: the listing is cut after a few lines)
        result.add("outside-folder", [*strays, *result.details.get("outside-folder", [])])
    if args.out:
        Path(args.out).write_text(json.dumps(result.to_dict(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(result.to_dict(), indent=1, ensure_ascii=False))
    else:
        print(result.summary())
        for key, hits in result.details.items():
            for h in hits[:10]:
                print(f"  {key}: " + (f"line {h.line}: {h.text}" if isinstance(h, gates.Hit) else str(h)))
        for note in result.notes:                 # reported, never a failure (a bare `import Mathlib`)
            print(f"  note: {note}")
    return result.exit_code


SIGNS_UNREADABLE = 4      # `signs`: the README or the names file cannot be read


def signs_cmd(args) -> int:
    """The citations of other roadmaps on a README's `*Needs:*` lines and in its Dependencies paragraphs that the
    content repository's reader drops, or will drop once the README has a section of the same number
    (`depgraph.sign_problems`), one per line with its corrected form, then the places where a shorthand may
    stand for another roadmap (`depgraph.sign_notes`), under a heading of their own. Exit 1 when there is a
    problem (notes never count), `SIGNS_UNREADABLE` when the README or the names file cannot be read. The
    roadmaps a citation can name: those of `--names` (one per line, `#` comments), else those on main and in the
    open roadmap pull requests, from this host's index. What a cited roadmap defines is read from its README in
    the tree that holds the README (the folder above the configuration's active and completed directories)."""
    readme = Path(args.readme)
    try:
        text = readme.read_text(encoding="utf-8")
        names = set(depgraph.read_order(Path(args.names).read_text(encoding="utf-8"))) if args.names else None
    except (OSError, UnicodeDecodeError) as exc:
        print(f"signs: cannot read {getattr(exc, 'filename', None) or readme}: {getattr(exc, 'strerror', None) or exc}",
              file=sys.stderr)
        return SIGNS_UNREADABLE
    if names is None:
        index = openroadmaps.load(_load(args).state_dir())
        if not index:
            raise SystemExit("signs: give --names FILE, or index the open roadmap pull requests with "
                             "`roadmaps refresh`")
        names = set(index.get("main_roadmaps", [])) | {n for p in index.get("prs", []) for n in p["roadmaps"]}
    folders = (config.Roadmap().active_dir, config.Roadmap().completed_dir)
    root = next((d for d in readme.resolve().parents if any((d / f).is_dir() for f in folders)), None)
    bases = [root / f for f in folders if (root / f).is_dir()] if root else [readme.resolve().parent.parent]
    texts: dict[str, list[str]] = {}

    def defines(name: str, ident: str) -> bool:
        if name not in texts:
            texts[name] = [p.read_text(encoding="utf-8", errors="replace")
                           for base in bases for p in sorted(base.glob(f"**/{name}/README.md"))]
        return any(citereader.defines_section(t, ident) for t in texts[name])
    own = args.own or readme.resolve().parent.name
    names = {n.rsplit("/", 1)[-1] for n in names}
    problems = depgraph.sign_problems(text, own, names, defines=defines)
    for problem in problems:
        print(f"{readme}: {problem}")
    print(f"signs: {len(problems)} problem(s)" + (f"; the rule: {depgraph.SIGNS_RULE}" if problems else ""))
    notes = depgraph.sign_notes(text, own, names)
    if notes:
        print(f"signs: {len(notes)} note(s), not problems: places where a shorthand may stand for another roadmap")
        for note in notes:
            print(f"{readme}: {note}")
    return 1 if problems else 0


def fingerprints_cmd(args) -> int:
    """The fingerprint-change record of roadmap pull requests (`fprecords`): the check's report of one
    (`--pr`), one line a pull request (`--prs`), a kinds file to fill (`--template`), or the record built
    from a kinds file (`--kinds`), shown with its diff, and with `--yes` committed and pushed to the pull
    request's branch. Exit 0 when nothing
    is unclassified and there is no problem, 1 otherwise, 2 on a usage or infrastructure failure."""
    from . import fprecords

    def usage(text: str) -> int:
        print(f"fingerprints: {text}", file=sys.stderr)
        return 2
    if bool(args.pr) == bool(args.prs):
        return usage("name one pull request with --pr N, or several with --prs N,M,...")
    try:
        numbers = [int(x) for x in args.prs.split(",") if x.strip()] if args.prs else [args.pr]
    except ValueError:
        return usage(f"--prs takes pull request numbers separated by commas, not {args.prs!r}")
    if args.template and (args.prs or args.kinds or args.json or args.yes or args.note or args.roadmap_entries
                          or args.partial):
        return usage("--template FILE takes one pull request (--pr N) and nothing else")
    if not args.kinds and (args.yes or args.note or args.roadmap_entries or args.partial):
        return usage("--yes, --note, --roadmap-entries and --partial go with --kinds FILE")
    if args.kinds and (args.prs or args.json):
        return usage("--kinds takes one pull request (--pr N) and prints text")
    kinds = ""
    if args.kinds:
        try:
            kinds = Path(args.kinds).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return usage(f"cannot read {args.kinds}: {getattr(exc, 'strerror', None) or exc}")
    cfg = _load(args)
    write = args.yes and not args.dry_run
    ctx = _bot_context(args, cfg, not write)
    try:
        if args.template:
            return fprecords.write_template(ctx, args.pr, Path(args.template), out=lambda line: print(line, flush=True))
        if args.prs:
            return fprecords.sweep(ctx, numbers, as_json=args.json, out=lambda line: print(line, flush=True))
        if args.kinds:
            return fprecords.record(ctx, args.pr, kinds, kinds_name=args.kinds, note=args.note,
                                    roadmap_entries=args.roadmap_entries, partial=args.partial, write=write,
                                    out=lambda line: print(line, flush=True))
        return fprecords.report(ctx, args.pr, as_json=args.json, out=lambda line: print(line, flush=True))
    except (gitops.GitError, GHError) as exc:
        print(fprecords.printable(f"fingerprints: {(str(exc).splitlines() or [type(exc).__name__])[0][:300]}"),
              file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - a failure of the command is status 2, never a finding's 1
        print(fprecords.printable(f"fingerprints: the command failed: {type(exc).__name__}: "
                                  f"{(str(exc).splitlines() or [''])[0][:300]}"), file=sys.stderr)
        return 2


# --- merge-order, sources, board ------------------------------------------------------------------

def _bot_context(args, cfg, dry: bool):
    from .lanes import Context
    gh = GH(dry_run=dry)
    try:
        login = gh.login()
    except GHError:
        login = "unknown"
    b = _board(cfg, gh)
    return Context(cfg=cfg, gh=gh, board=b, claims=None, worker_id="board", operator=login,
                   agent="", model="", conf=_local_conf(args, cfg), dry_run=dry,
                   review_identity=_review_identity(cfg, gh, b))


def merge_order(args) -> int:
    from .mergeorder import refresh
    cfg = _load(args)
    ctx = _bot_context(args, cfg, args.dry_run)
    for line in refresh(ctx, only={args.pr} if args.pr else None, listing=args.list):
        print(line)
    return 0


def summary_cmd(args) -> int:
    """Write the summary block of the pull requests named (or, with --all, of the open ones whose
    block is of the wrong kind; with --missing also of those without a block)."""
    from . import summary
    cfg = _load(args)
    ctx = _bot_context(args, cfg, args.dry_run)
    if not args.pr and not args.all:
        print("summary: name a pull request with --pr, or pass --all", file=sys.stderr)
        return 2
    known = {} if args.pr else summary.candidates(ctx, missing=args.missing)
    numbers = sorted(set(args.pr)) if args.pr else list(known)
    agent = args.agent or "claude"
    model = args.model or (cfg.agents.codex_model if agent == "codex" else cfg.agents.claude_model)
    lines = summary.refresh(ctx, numbers, agent=agent, model=model, force=args.force,
                            missing=args.missing or bool(args.pr), listing=args.list, known=known,
                            report=lambda line: print(line, flush=True))
    return 1 if any("refused" in line or "failed" in line for line in lines) else 0


def layout_cmd(args) -> int:
    """Reorder a README's sections (`layout.reorder`): a local file, or the READMEs of open roadmap pull
    requests (`relayout.run`; a dry run unless --yes)."""
    from . import relayout
    if args.readme:
        if args.pr or args.author or args.pool:
            print("layout: give a README or pull requests, not both", file=sys.stderr)
            return 2
        line, code = relayout.local(args.readme, write=args.write)
        print(line)
        return code
    if not (args.pr or args.author or args.pool or (args.ask and args.others)):
        print("layout: name pull requests with --pr, authors with --author, or pass --pool (with --ask: --others)",
              file=sys.stderr)
        return 2
    if args.pace < 0 or args.limit < 0:
        print("layout: --pace and --limit are never negative", file=sys.stderr)
        return 2
    cfg = _load(args)
    write = args.yes and not args.dry_run
    ctx = _bot_context(args, cfg, not write)
    if args.ask:
        from . import layout, layoutask
        if args.withdraw:
            if not args.pr or args.author or args.others:
                print("layout --ask --withdraw: name the pull requests with --pr", file=sys.stderr)
                return 2
            layoutask.withdraw(ctx, args.pr, write=write, report=lambda line: print(line, flush=True))
            return 0
        kinds = [k.strip() for k in args.needs.split(",") if k.strip()] if args.needs else list(layout.NEEDS)
        if args.pool or any(k not in layout.NEEDS for k in kinds):
            print(f"layout --ask: not with --pool; --needs takes {', '.join(layout.NEEDS)}", file=sys.stderr)
            return 2
        lines = layoutask.run(ctx, numbers=args.pr, authors=args.author, others=args.others, kinds=kinds, write=write,
                              pace=args.pace, limit=args.limit, again=args.again,
                              report=lambda line: print(line, flush=True))
        return 1 if any(line.startswith("stopped") or ": not asked:" in line for line in lines) else 0
    lines = relayout.run(ctx, numbers=args.pr, authors=args.author, pool=args.pool, write=write, pace=args.pace,
                         limit=args.limit, accepted_only=args.accepted_only, report=lambda line: print(line, flush=True))
    return 1 if any(line.startswith("stopped") or ": not pushed:" in line for line in lines) else 0


def overview_cmd(args) -> int:
    """Rewrite the opening of the READMEs of open roadmap pull requests as an overview, with the sections
    in the new order (`overview.run`; proposals only unless --yes)."""
    from . import overview
    if not (args.pr or args.author or args.pool):
        print("overview: name pull requests with --pr, authors with --author, or pass --pool", file=sys.stderr)
        return 2
    if args.pace < 0 or args.limit < 0:
        print("overview: --pace and --limit are never negative", file=sys.stderr)
        return 2
    cfg = _load(args)
    write = args.yes and not args.dry_run
    ctx = _bot_context(args, cfg, not write)
    agent = args.agent or "claude"
    model = args.model or (cfg.agents.codex_model if agent == "codex" else cfg.agents.claude_model)
    lines = overview.run(ctx, numbers=args.pr, authors=args.author, pool=args.pool, write=write, pace=args.pace,
                         limit=args.limit, accepted_only=args.accepted_only, listing=args.list, force=args.force,
                         agent=agent, model=model, report=lambda line: print(line, flush=True),
                         check=not args.no_check, check_agent=args.check_agent, check_model=args.check_model)
    return 1 if any(line.startswith("stopped") or ": not pushed:" in line for line in lines) else 0


def reformat_reviews_cmd(args) -> int:
    """Rebuild the latest AI review of each roadmap folder of the open roadmap pull requests in the
    posted layout (`reformat.run`; a dry run unless --yes)."""
    from . import reformat
    if args.pace < 0 or args.limit < 0:
        print("reformat-reviews: --pace and --limit are never negative", file=sys.stderr)
        return 2
    cfg = _load(args)
    write = args.yes and not args.dry_run
    ctx = _bot_context(args, cfg, not write)
    lines = reformat.run(ctx, numbers=args.pr, logins=args.login, write=write, pace=args.pace, limit=args.limit,
                         report=lambda line: print(line, flush=True))
    return 1 if any(line.startswith("stopped") or " not edited: " in line for line in lines) else 0


def sources_cmd(args) -> int:
    cfg = _load(args)
    s = cfg.sources
    deny = sources.deny_list(s.deny)
    if args.action == "classify":
        cls, entry = sources.classify_match(args.target, s.allow, deny)
        print(f"{cls} ({entry})" if entry else cls)
        return 0
    if args.action == "check":
        problems = sources.validate_manifest(sources.load_manifest(Path(args.target)), s.allow, deny, s.uncertified_ok)
        for p in problems:
            print(p)
        print(f"{args.target}: {len(problems)} problem(s)")
        return 1 if problems else 0
    if args.action == "request":
        items = references.read_missing(Path(args.target))
        text = references.request_comment(args.job or "<job>", args.roadmap or "<roadmap>", items)
        if not args.post:
            print(text)
            return 0
        ctx = _bot_context(args, cfg, args.dry_run)
        job = ctx.board.find(args.job)
        if not job:
            raise SystemExit(f"unknown job {args.job}")
        ctx.board.comment(job.number, text)
        ctx.board.set_state(job, "needs-references")
        return 0
    if args.action == "ocr":
        return _ocr(cfg, Path(args.target), args.out)
    fet = fetcher.Fetcher(fetcher.client_from_config(cfg), sources.cache_root(cfg.state_dir()), s)
    if args.action == "cache":
        failed = 0
        for a in fet.materialize(sources.load_manifest(Path(args.target))):
            failed += bool(a.permanent)
            print(f"{a.id}\t{a.text if a.text else 'unavailable: ' + a.problem}")
        return 1 if failed else 0
    return _fetch(args, cfg, fet)


def _fetch(args, cfg: config.Config, fet: fetcher.Fetcher) -> int:
    """`sources fetch`: resolve, download, extract; record the entry; on failure, the [[missing]] table."""
    s = cfg.sources
    if args.licence_class and args.licence_class not in config.LICENCE_CLASSES:
        raise SystemExit(f"--licence-class must be one of {', '.join(config.LICENCE_CLASSES)}")
    cit = fetcher.parse_citation(args.target, authors=args.authors, title=args.title, year=args.year)
    out = fet.fetch(cit, licence_class=args.licence_class)
    manifest = path = None
    if args.manifest:
        path = Path(args.manifest)
        manifest = sources.load_manifest(path) if path.is_file() else sources.new_manifest(path.parent.name)
    entry = dict(out.entry)
    existing = None
    if manifest is not None:
        existing = sources.find_source(manifest, id=args.id, doi=entry.get("doi", ""), arxiv=entry.get("arxiv", ""),
                                       sha256=entry.get("sha256", ""))
    taken = {str(e.get("id", "")) for e in (manifest or {}).get("source", [])}
    entry["id"] = args.id or (existing or {}).get("id") or sources.citation_key(entry.get("authors", ""), entry.get("year", ""), taken)
    for key, value in (("locator_scheme", args.locator_scheme), ("locator", args.locator)):
        if value:
            entry[key] = value
    if args.cited_for:
        entry["cited_for"] = list(args.cited_for)
    if args.json:
        print(json.dumps({"status": out.status, "entry": entry, "file": str(out.file or ""), "text": str(out.text or ""),
                          "tried": out.tried, "note": out.note}, indent=1, ensure_ascii=False))
    else:
        for line in out.tried:
            print(f"  tried: {line}")
    accepted = out.status == "fetched" or (out.status == "uncertified" and s.uncertified_ok)
    if accepted and manifest is not None:
        action = sources.upsert_source(manifest, entry, add_only=args.add_only)
        sources.save_manifest(path, manifest)
        if not args.json:
            print(f"{action} {entry['id']} in {path}")
        if not (existing or {}).get("locator_scheme") and not entry.get("locator_scheme"):
            print(f"warning: {entry['id']} has no locator_scheme yet (pass --locator-scheme)", file=sys.stderr)
    if not args.json:
        if out.status == "fetched":
            print(f"{entry['id']}: {out.entry.get('licence_class')} text from {out.entry.get('fetched_from') or 'a local file'}")
            print(f"file: {out.file}")
            print(f"text: {out.text}" + (f" ({out.note})" if out.note else ""))
        else:
            print(f"{entry['id']}: {out.status}: {out.note}")
    if accepted:
        return 0
    if args.missing_out and not out.transient:
        references.add_missing(Path(args.missing_out), references.MissingReference(
            authors=str(entry.get("authors") or args.authors), title=str(entry.get("title") or args.title or args.target),
            year=str(entry.get("year") or args.year), needed_for=", ".join(args.cited_for) or "see the report",
            tried=out.tried[-6:], key=entry["id"], doi=str(entry.get("doi", "")),
            url=args.target if cit.kind == "url" else "", locator_scheme=args.locator_scheme, locator=args.locator))
        print(f"recorded {entry['id']} in {args.missing_out}", file=sys.stderr if args.json else sys.stdout)
    return 1


def _ocr(cfg: config.Config, pdf: Path, out: str) -> int:
    inside = sources.enclosing_checkout(Path(out)) if out else None
    if inside:
        print(f"--out {out} is inside the git checkout {inside}: extracted text never enters a repository "
              "(write it outside, or let the sources cache keep it)", file=sys.stderr)
        return 2
    reason = sources.ocr_status()
    if reason:
        print(reason, file=sys.stderr)
        return 2
    pages = sources.ocr_pdf_pages(pdf, dpi=cfg.sources.ocr_dpi)
    text = sources.numbered_text(pages, [f"OCR of {pdf.name} (RapidOCR, {cfg.sources.ocr_dpi} dpi; {len(pages)} pages)."])
    if out:
        Path(out).write_text(text, encoding="utf-8")
        print(out)
    else:
        sys.stdout.write(text)
    return 0


def tail_cmd(args) -> int:
    cfg = _load(args)
    wdir = paths.worker_dir(cfg.project.name, args.worker_id)
    if not wdir.is_dir():
        raise SystemExit(f"no worker {args.worker_id!r} on this host ({wdir})")
    try:
        watch.tail(wdir, job=args.job)
    except KeyboardInterrupt:
        return 0
    return 0


def status_cmd(args) -> int:
    cfg = _load(args)
    gh = GH()
    issues = gh.api(f"repos/{cfg.repositories.board_repo()}/issues?labels={cfg.board.namespace_label}"
                    f"&state={'all' if args.all else 'open'}&per_page=100", paginate=True)
    leases = {}
    if cfg.repositories.claims:
        shared = claims.Claims(repo=cfg.repositories.claims,
                               gitdir=cfg.state_dir() / "claims" / (cfg.repositories.claims.replace("/", "__") + ".git"),
                               owner="status", operator="", project=cfg.project.name)
        try:
            keys = shared.live_keys(f"roadmap/{cfg.project.name}/job/")
        except (OSError, subprocess.SubprocessError):
            keys = []
        leases = {k: lease for k in keys if (lease := shared.read(k))}
    print(watch.status(Board(cfg, gh), issues, leases, cfg.project.name, include_done=args.all))
    return 0


def overlaps_text(state: Path, index: dict, args, adding: bool = False) -> str:
    """`roadmaps overlaps`: every open pull request's (no target), or one roadmap's: a README path (a
    package's, its name the folder's or `--name`), or a roadmap name, read at `--pr`'s head, else on
    main, else at the first open pull request that carries it. `adding`: `[roadmap] supplier_gaps =
    "add"`, under which the ids two open pull requests add to one roadmap are listed too."""
    if not args.target:
        return overlaps.report_all(state, index, adding=adding)
    readme = Path(args.target)
    if args.target.endswith(".md") and readme.is_file():
        name = args.name or readme.parent.name
        return overlaps.report(state, index, name, readme.read_text(encoding="utf-8"), pr=args.pr, adding=adding)[0]
    # Overlap facts are made pull request by pull request: an aggregate is not one of them.
    places = openroadmaps.sources_for(index, args.target, aggregates=False)
    if args.pr:
        places = [(label, ref) for label, ref in places if label == f"#{args.pr}"]
    if not places:
        raise SystemExit(f"no roadmap {args.target} on main or in an open roadmap pull request"
                         + (f" #{args.pr}" if args.pr else ""))
    label, ref = places[0]
    text = openroadmaps.read(state, index, ref, args.target)
    if not text:
        raise SystemExit(f"{args.target} has no README.md at {label}")
    pr = int(label[1:]) if label.startswith("#") else 0
    return overlaps.report(state, index, args.target, text, pr=pr, adding=adding)[0]


def aggregates_text(index: dict) -> str:
    """` and N aggregates (...)` for the count lines of `roadmaps refresh` and `list`: '' with none."""
    n = len(index.get("aggregates", []))
    return (f" and {n} aggregate{'s' if n != 1 else ''} (each carries, in one piece, roadmaps its members add)"
            if n else "")


def roadmaps_cmd(args) -> int:
    """The open roadmap pull requests: refresh the host's index, list, search, show a file, resolve a
    README's citations, list their overlaps, keep the dependency label (`dependency-labels`), list the
    imports the library pins of their merge lack (`stale-imports`). Only `refresh`, `dependency-labels`
    and `stale-imports` read GitHub; the rest works from the local mirror."""
    cfg = _load(args)
    state = cfg.state_dir()
    if args.action == "stale-imports":
        from . import pinnedimports
        index = openroadmaps.refresh(GH(), cfg, force=True, any_file=True)
        for line in pinnedimports.report(state, index, cfg.prreview.pinned_packages, only=args.pr,
                                         trusted=set(cfg.roadmap.pool)):
            print(line)
        return 0
    if args.action == "dependency-labels":
        from . import deplabels
        label = args.label or cfg.prreview.dependency_label
        if not label:
            raise SystemExit("roadmaps dependency-labels: give --label, or set [prreview] dependency_label")
        approval = args.approval_label or cfg.prreview.approval_label
        for line in deplabels.run(_bot_context(args, cfg, dry=not args.yes), label, approval):
            print(line)
        return 0
    if args.action == "refresh":
        index = openroadmaps.refresh(GH(), cfg, force=True)
        print(f"{len(index['prs'])} open roadmap pull requests{aggregates_text(index)} indexed at {index['at']} "
              f"(main {index['main'][:7]})")
        return 0
    index = openroadmaps.load(state)
    if not index:
        raise SystemExit("no index of the open roadmap pull requests on this host: run `roadmaps refresh`")
    if args.action == "list":
        print(f"{len(index['prs'])} open roadmap pull requests{aggregates_text(index)}, index of {index['at']}:")
        print("\n".join(openroadmaps.rows(index)))
        return 0
    if args.action == "overlaps":
        text = overlaps_text(state, index, args, config.adds_to_suppliers(cfg))
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        sys.stdout.write(text)
        return 0
    if not args.target:
        wanted = {"grep": "pattern", "show": "roadmap name"}.get(args.action, "README path")
        raise SystemExit(f"roadmaps {args.action}: give a {wanted}")
    if args.action == "grep":
        try:
            lines = openroadmaps.grep(state, index, args.target, fixed=args.fixed, ignore_case=args.ignore_case,
                                      lean=not args.readme_only, readme=not args.lean_only, limit=args.limit)
        except ValueError as exc:
            raise SystemExit(f"roadmaps grep: {exc}") from exc
        print("\n".join(lines) if lines else "no match on main or in any open roadmap pull request")
        return 0
    if args.action == "show":
        places = openroadmaps.sources_for(index, args.target)
        if args.pr:      # by its ref: an aggregate's label is `#N (aggregate)`
            places = [(label, ref) for label, ref in places if ref == openroadmaps.pr_ref(args.pr)]
        if not places:
            raise SystemExit(f"no roadmap {args.target} on main or in an open roadmap pull request"
                             + (f" #{args.pr}" if args.pr else ""))
        label, ref = places[0]
        text = openroadmaps.read(state, index, ref, args.target, args.file)
        if not text:
            raise SystemExit(f"{args.target} has no {args.file} at {label}")
        sys.stdout.write(f"<!-- {args.target}/{args.file} at {label} -->\n" + text)
        return 0
    readme = Path(args.target)
    lean = Path(args.lean) if args.lean else readme.parent / "Suggested.lean"
    packages = Path(args.packages) if args.packages else openroadmaps.packages_dir()
    citations, names, note = openroadmaps.resolve(
        state, index, readme.read_text(encoding="utf-8"), own=args.name or readme.parent.name,
        lean=lean.read_text(encoding="utf-8") if lean.is_file() else "", packages=packages)
    text = openroadmaps.report(citations, names, note, index, str(readme))
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


def usage_cmd(args) -> int:
    """The agent runs' token usage on this host, summed by lane (or job, agent, model, worker, day)."""
    cfg = _load(args)
    worker = paths.sanitize_worker_id(args.worker_id) if args.worker_id else ""
    records = usage_mod.load(cfg.state_dir(), worker)
    rows = usage_mod.summarize(records, by=args.by, since=args.since)
    if args.json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
    elif not rows:
        print("no agent run recorded yet" + (f" by {args.worker_id}" if args.worker_id else "") + " on this host")
    else:
        print(usage_mod.table(rows, args.by))
    return 0


RATE_WARN = 200      # a board run warns when fewer REST requests than this are left this hour


def api_budget(gh, repo: str) -> list[str]:
    """The lines a board run ends with: the REST requests it made and what the token has left."""
    calls = getattr(gh, "calls", 0)
    budget = gh.rate_limit(repo) if hasattr(gh, "rate_limit") else {}
    if not budget.get("limit"):
        return [f"GitHub API calls this run: {calls} (rate limit not readable)"]
    resets = time.strftime("%H:%MZ", time.gmtime(budget.get("reset", 0)))
    first = (f"GitHub API calls this run: {calls} (rate limit remaining {budget.get('remaining', '?')}/{budget['limit']}, "
             f"resets {resets})")
    lines = [first]
    if budget.get("remaining", RATE_WARN) < RATE_WARN:
        lines.append(f"WARN: only {budget['remaining']} GitHub API requests left until {resets}; runs of the board "
                     "share this budget")
    return lines


def board_cmd(args) -> int:
    """A board maintenance run, ending with the REST requests it made and the token's budget. Its
    reads of git objects at full commit shas go through the object cache in the state directory
    (`prbatch.use_cache`; it stays off when the file cannot be opened), and it ends with what that
    cache answered."""
    if args.step and args.action != "errata":
        raise SystemExit(f"board {args.action}: unexpected argument {args.step!r}")
    if args.prune_order and args.action != "sync":
        raise SystemExit("--prune-order goes with `board sync`")
    if args.reviews_only and (args.action != "sync" or args.prune_order):
        raise SystemExit("--reviews-only goes with `board sync`, without --prune-order")
    if args.wait_lock and not args.reviews_only:
        raise SystemExit("--wait-lock goes with `board sync --reviews-only`")
    cfg = _load(args)
    ctx = _bot_context(args, cfg, dry=args.dry_run or not args.yes)
    ctx.board.incremental = True        # one run reads the board many times: after the first, only what changed
    prbatch.use_cache(cfg.state_dir() / "git-objects.sqlite")
    try:
        return board_run(args, cfg, ctx)
    finally:
        for line in api_budget(ctx.gh, cfg.repositories.board_repo()) + prbatch.cache_lines():
            print(line)
        prbatch.use_cache(None)


def board_run(args, cfg, ctx) -> int:
    """Every `board` run that writes (`--yes`; `stale` only with `--release`) holds the board lock for
    its whole length, one run at a time, hosted or local: a heartbeat renews it, and once it is lost
    (another run took it over, or no renewal succeeded before it expired) every further GitHub write
    raises and the run stops, exit 1. A run that finds the lock held says so and exits 0 having done
    nothing; one that cannot take it (no push access, no network) does nothing either, exit 1.

    One step does not wait for the board: a `board sync` that finds it held still reads the
    pull-request reviews (`_reviews_only`). An intake with many submissions to merge holds the board
    for most of an hour, run after run, and the reviews of pull requests repaired meanwhile would
    otherwise be filed, and the review label set, once per intake. `board sync --reviews-only` is
    that step and nothing else, whoever holds the board: a schedule that runs beside a hosted board
    run asks for it, so that it never takes the board from the run it is running beside. With
    `--pr N` it is that step for one pull request of the content repository (`_reviews_of_one`)."""
    from . import intake
    write = args.yes and not args.dry_run
    if args.reviews_only and not write:
        for out in intake.sync_pr_reviews(ctx, only=args.pr):
            print(out)
        return 0
    if not write or (args.action == "stale" and not args.release):
        return _board_steps(args, cfg, ctx, intake, write)
    if args.reviews_only:
        lock = intake.board_lock(cfg, ctx, pr=args.pr)
        if args.pr:
            return _reviews_of_one(cfg, ctx, intake, lock, args.pr,
                                   wait=args.wait_lock if args.wait_lock > 0 else intake.SINGLE_WAIT)
        return _reviews_only(cfg, ctx, intake, lock, wait=max(0, args.wait_lock))
    lock, key = intake.board_lock(cfg, ctx), intake.lock_key(cfg.project.name)
    status, line = intake.take_lock(lock, cfg.project.name)
    if status == claims.HELD and args.action == "sync" and cfg.prreview.enabled:
        print(line.removesuffix("nothing done") + "pull-request reviews only")
        return _reviews_only(cfg, ctx, intake, lock)
    if line:
        print(line)
    if status != claims.ACQUIRED:
        return 0 if status == claims.HELD else 1
    try:
        with claims.Heartbeat(lock, key, intake.LOCK_TTL, intake.LOCK_RENEW, gh=ctx.gh, log=print):
            return _board_steps(args, cfg, ctx, intake, write, lock=lock)
    except claims.LeaseLost as exc:
        print(f"stopped: {exc}; the next run carries on")
        return 1
    finally:
        lock.release(key)


REVIEWS_LOCK_POLL = 20.0      # seconds between two tries for a reviews lock another run holds (`--wait-lock`)


def _reviews_only(cfg, ctx, intake, lock, wait: int = 0) -> int:
    """`board sync` while another run holds the board, or with `--reviews-only`: the pull-request
    reviews alone, under the reviews lock (`intake.take_reviews_lock`), which a full sync takes for
    the same step. That step reads the board and the content repository, sets the review label, and
    closes or files PRREVIEW jobs, which no other board step creates.

    `wait` (`--wait-lock`): seconds to wait for a lock another run holds before leaving the step to
    that run. The hosted workflow's token writes to the board repository only: its pass files and
    closes the rounds but cannot set the review label on the content repository (it logs `... not
    added (... HTTP 403)`). On a busy board hosted runs hold the lock one after another, so a run
    that can label and yields every time leaves accepted pull requests unlabelled (2026-11-19: three
    ticks in a row yielded to hosted passes, half an hour of the hour that four accepted pull
    requests waited for their label). Such a run waits its turn. A lock a run for one pull request
    holds (`intake.single_pr_holder`) is waited for, at most `intake.SINGLE_HOLD` seconds whatever
    `wait` says: that run does the step for its own pull request only.

    The lock is renewed while the pass lasts (`intake.holding`), and the pass does the step itself for
    the runs for one pull request that ask for a turn meanwhile (`intake.sync_pr_reviews`'s `lock`,
    `_reviews_of_one`). The lines of the slices it finished are printed when it stops or raises. The board
    is read once what is left of `intake.SETTLE` since the last rounds the previous holder filed has
    passed (`intake.settle_for`), and the lock is given up with the record of this run's
    (`intake.give_up`)."""
    project = cfg.project.name
    key = intake.reviews_key(project)
    start = time.monotonic()
    deadline, told = start + wait, False
    while True:
        since, steady = claims.lease_start()
        status, line = intake.take_reviews_lock(lock, project)
        if status != claims.HELD:
            break
        until = max(deadline, start + intake.SINGLE_HOLD) if intake.single_pr_holder(lock, project) else deadline
        left = until - time.monotonic()
        if left <= 0:
            break
        if not told:
            print(line.removesuffix("; left to that run") + f"; waiting up to {until - start:.0f} s for it")
            told = True
        time.sleep(min(REVIEWS_LOCK_POLL, left))
    if line:
        print(line)
    if status != claims.ACQUIRED:
        return 0 if status == claims.HELD else 1
    lines: list[str] = []
    record, taken, filed = intake.handed_over(lock, project), time.monotonic(), {}
    try:
        with intake.holding(lock, key, intake.LOCK_TTL, intake.LOCK_RENEW, gh=ctx.gh, log=print, since=since,
                            steady_since=steady):
            intake.sync_pr_reviews(ctx, lock=lock, out=lines, settle=intake.settle_for(record, told), last_filed=filed)
        return 0
    except GHError as exc:
        lines.append(f"sync pull-request reviews: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]})")
        return 1
    except claims.LeaseLost as exc:
        lines.append(f"stopped: {exc}; the next run carries on")
        return 1
    finally:
        for out in lines:
            print(out)
        intake.give_up(lock, project, record, filed, taken)


def _reviews_of_one(cfg, ctx, intake, lock, pr: int, wait: int) -> int:
    """`board sync --reviews-only --pr N`: the pull-request reviews step for pull request N alone
    (`intake.sync_pr_reviews`'s `only`), read afresh, under the reviews lock, taken under a lease that
    names the pull request (`intake.lock_owner`) and lives `intake.SINGLE_TTL` seconds unless renewed.

    A run that finds the lock held asks for a turn (`intake.turn_key`: a request of its own, so that a
    second run for the same pull request asks again) and then, every `intake.TURN_POLL` seconds, looks
    whether its request is still there, and tries for the lock. A full pass that holds the lock does
    the step for that pull request itself, from reads it makes after it listed the request, and then
    deletes the request: once the request is gone (a listing that succeeded says so), the run is done
    (`pull-request reviews: #N done by the run that holds the lock`). When the lock comes free first
    (a run for another pull request held it, or the pass ended without doing it), the run takes it,
    deletes its request and does the step. After `wait` seconds (`--wait-lock`, else
    `intake.SINGLE_WAIT`) it deletes its request and leaves the step to the next run. A request that
    could not be written is said to be so, and the run waits for the lock alone; a look that fails is
    no answer. The run deletes its request whatever ends it; one a killed run leaves is answered by the
    next full pass, which does the step for that pull request once and deletes it. A pass whose step for
    the pull request left it to the next run keeps the request, and the run goes on waiting. The board is
    read once what is left of `intake.SETTLE` since the last rounds of the pull request's folders' names
    were filed has passed (`intake.settle_for`), whose listing may not show them yet, and the lock is
    given up with the record of this run's (`intake.give_up`). An aggregate is left to the full passes
    at once (`#N: not handled alone (...)`), as the step would leave it."""
    project = cfg.project.name
    if pr in set(cfg.prreview.aggregate_prs):
        print(f"#{pr}: not handled alone (an aggregate: its label follows its members, which a full pass reads)")
        return 0
    key, ask = intake.reviews_key(project), intake.turn_key(project, pr, lock.owner)
    deadline, asked, told = time.monotonic() + wait, False, False
    try:
        while True:
            if asked and intake.request_standing(lock, ask) is False:
                asked = False
                print(f"pull-request reviews: #{pr} done by the run that holds the lock")
                return 0
            since, steady = claims.lease_start()
            status, line = intake.take_reviews_lock(lock, project, ttl=intake.SINGLE_TTL)
            if status != claims.HELD:
                break
            left = deadline - time.monotonic()
            if left <= 0:
                print(line.removesuffix("; left to that run") + f"; #{pr} left to the next run")
                return 0
            if not told:
                asked = intake.ask_for_turn(lock, ask, wait + 2 * int(intake.TURN_POLL)) == claims.ACQUIRED
                print(line.removesuffix("; left to that run")
                      + (f"; asked for a turn for #{pr}" if asked else
                         f"; a turn for #{pr} could not be asked for (the request could not be written)")
                      + f"; waiting up to {wait} s for it")
                told = True
            time.sleep(min(intake.TURN_POLL, left))
        if line:
            print(line)
        if status != claims.ACQUIRED:
            return 1
        if asked:
            lock.release(ask)
            asked = False
        lines: list[str] = []
        record, taken, filed = intake.handed_over(lock, project), time.monotonic(), {}
        try:
            with intake.holding(lock, key, intake.SINGLE_TTL, intake.SINGLE_RENEW, gh=ctx.gh, log=print, since=since,
                                steady_since=steady):
                intake.sync_pr_reviews(ctx, only=pr, out=lines, settle=intake.settle_for(record, told),
                                       last_filed=filed)
            return 0
        except GHError as exc:
            lines.append(f"sync pull-request reviews: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]})")
            return 1
        except claims.LeaseLost as exc:
            lines.append(f"stopped: {exc}; the next run carries on")
            return 1
        finally:
            for out in lines:
                print(out)
            intake.give_up(lock, project, record, filed, taken)
    finally:
        if asked:
            lock.release(ask)


def _board_steps(args, cfg, ctx, intake, write: bool, lock=None) -> int:
    shared = None
    if cfg.repositories.claims:
        shared = claims.Claims(repo=cfg.repositories.claims,
                               gitdir=cfg.state_dir() / "claims" / (cfg.repositories.claims.replace("/", "__") + ".git"),
                               owner=f"{ctx.operator}/board", operator=ctx.operator, project=cfg.project.name,
                               dry_run=ctx.dry_run)
    if args.action in ("intake", "references"):
        skipped: list[str] = []
        if args.action == "intake":
            try:
                for line in intake.repair_duplicates(ctx, shared, yes=write):
                    print(line)
            except GHError as exc:
                print(f"duplicates: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]})")
            skipped += [f"#{n}" for n in intake.intake_open(ctx, write, only=args.pr or 0, shared=shared)]
            if not args.pr:
                try:
                    for line in intake.reconcile_merged(ctx, yes=write):
                        print(line)
                except GHError as exc:
                    print(f"merged submissions: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]})")
        if not args.pr:
            for line in references.resume_all(ctx, ctx.sources_fetcher(), yes=write):
                print(line)
        if args.action == "intake":
            for line in boardpr.scan(ctx, shared, yes=write):
                print(line)
                if ": skipped: GitHub did not answer" in line:
                    skipped.append(line.split(":", 1)[0])
            if not args.pr:
                # A roadmap the order lists above one of its suppliers moves after the last of them (a
                # catch-up: its trouble is logged, as the import backfill's is, and fails no run).
                try:
                    for line in intake.replace_upward_roadmaps(ctx, yes=write):
                        print(line)
                except (GHError, gitops.GitError, OSError) as exc:
                    print(f"merge order: suppliers not checked ({str(exc).splitlines()[0][:200]}); the next run "
                          "tries again")
        if skipped:
            print("skipped (GitHub errors; the next run tries again): " + ", ".join(dict.fromkeys(skipped)))
            return 1
        return 0
    if args.action == "resume":
        names = tuple(n.strip() for n in args.names.split(",") if n.strip())
        if not names:
            raise SystemExit("board resume needs --names A,B (the roadmaps to resume)")
        for line in intake.resume_unfollowed(ctx, names, yes=write):
            print(line)
        return 0
    if args.action == "import-explorer":
        if not args.source:
            raise SystemExit("board import-explorer needs --from <path to a checkout of the explorer>")
        kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip())
        unknown = [k for k in kinds if k not in explorer.STAGES]
        if unknown:
            raise SystemExit(f"--kinds: unknown {', '.join(unknown)} (kinds: {', '.join(explorer.STAGES)})")
        names = tuple(n.strip() for n in args.names.split(",") if n.strip())
        steps = explorer.import_explorer(ctx, Path(args.source).expanduser(), kinds or explorer.STAGES, names, yes=write)
        print(explorer.summary(steps))
        return 1 if any(s.failed for s in steps) else 0
    if args.action == "errata":
        # The errata of the roadmaps' sources: `seed` creates one job per roadmap not yet covered.
        if args.step != "seed":
            raise SystemExit("board errata: give the step: `board errata seed [--limit N] [--yes]`")
        for line in errata.seed(ctx, yes=write, limit=args.limit):
            print(line)
        return 0
    if args.action == "sync":
        steps = [("filers", lambda: filers.refresh(ctx)), ("targets", lambda: intake.sync_targets(ctx)),
                 ("states", lambda: intake.sync_states(ctx, shared)), ("expired", lambda: intake.sync_expired(ctx, shared)),
                 ("leases", lambda: intake.sync_leases(ctx, shared)),
                 ("gate rounds of closed pull requests", lambda: intake.supersede_closed_pr_gates(ctx, yes=write)),
                 ("waiting gate rounds", lambda: intake.supersede_waiting_gates(ctx, yes=write)),
                 ("pull requests", lambda: intake.sync_pull_requests(ctx)),
                 ("pull-request reviews", lambda: (intake.locked_pr_reviews(ctx, lock) if lock is not None
                                                   else intake.sync_pr_reviews(ctx))),
                 ("max rounds", lambda: intake.repark_capped(ctx)), ("origins", lambda: intake.sync_origins(ctx)),
                 ("gap registry", lambda: intake.note_gap_registry_blocks(ctx)),
                 ("review queue", lambda: boardpr.review_queue(ctx, yes=write)),
                 ("errata", lambda: errata.sync_errata(ctx, shared)), ("reports", lambda: reports.sync_reports(ctx))]
        if args.prune_order:      # only when asked: a deliberate, one-off clean-up of the merge order
            steps.insert(0, ("merge order prune", lambda: intake.prune_order(ctx, yes=write)))
        failed = []
        for name, step in steps:      # one step's GitHub trouble never stops the others
            try:
                for line in step():
                    print(line)
            except GHError as exc:
                failed.append(name)
                print(f"sync {name}: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]})")
        if failed:
            print("skipped (GitHub errors; the next run tries again): " + ", ".join(failed))
            return 1
        return 0
    for line in intake.stale(ctx, shared, release=args.release):
        print(line)
    return 0


# --- parser ---------------------------------------------------------------------------------------

class BuildVersion(argparse.Action):
    """`--version`: the installed build as a worker's start line names it (`build <version>+<hash>`,
    `build.build_id`), the version alone when the install cannot be read."""

    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, help="print the installed build, `<version>+<hash>`, as the "
                         "start line of a worker on it names it")

    def __call__(self, parser, namespace, values, option_string=None):
        print(f"tauceti-roadmap {build.build_id() or __version__}")
        parser.exit()


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tauceti-roadmap", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--conf", help="tauceti-roadmap.toml path or https URL")
    ap.add_argument("--overlay", help="this operator's host settings over the project file (default: $TAUCETI_ROADMAP_OVERLAY)")
    ap.add_argument("--dry-run", action="store_true", help="print GitHub writes instead of making them")
    ap.add_argument("--version", action=BuildVersion)
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="report the tools, credentials and configuration this host can use")

    t = sub.add_parser("targets", help="list targets, file one, or import the roadmap repository's intentions")
    t.add_argument("action", choices=["list", "file", "file-many", "import-intentions"])
    t.add_argument("--yes", action="store_true", help="import-intentions, file-many: write (default: dry run)")
    t.add_argument("--from", dest="source", default="", help="file-many: a TOML ([[target]]) or JSON Lines list")
    t.add_argument("--limit", type=int, default=10, help="import-intentions: at most this many per run (0: all)")
    t.add_argument("--number", type=int, default=0, help="import-intentions: only this intention issue")
    t.add_argument("--statement", default="")
    t.add_argument("--why", default="")
    t.add_argument("--sources", default="")
    t.add_argument("--name", default="")
    t.add_argument("--licence", default="")
    t.add_argument("--title", default="")

    w = sub.add_parser("work", help="run one round (or --loop) of the worker")
    w.add_argument("--worker-id", required=True)
    w.add_argument("--only", default="", help=f"comma list of kinds: {','.join(KINDS)}")
    w.add_argument("--agent", choices=config.AGENTS, default="")
    w.add_argument("--model", default="")
    w.add_argument("--job", default="", help="take only this job id")
    w.add_argument("--overflow", default="", metavar="KIND=MINUTES[,...]",
                   help="be the overflow for these kinds: take a job of the kind only once it has waited that many "
                        "minutes for the workers that have it first (e.g. prreview=30)")
    w.add_argument("--loop", action="store_true")
    w.add_argument("--status-file", default="", metavar="PATH",
                   help="one round only: write its outcome, exit status and token usage to PATH as JSON")
    w.add_argument("--private-claims", action="store_true",
                   help="work with leases in your own fork although the configured claims namespace is not writable")

    g = sub.add_parser("gate", help="run the push gates on a roadmap folder (exit 1 on any failure)")
    g.add_argument("worktree", nargs="?")
    g.add_argument("name_pos", nargs="?", metavar="Name")
    g.add_argument("--base", default="",
                   help="merge-base reference for the outside-folder diff: origin/<the branch the pull request merges "
                        "into>, e.g. origin/main, or a stacked pull request's base, origin/roadmap/<parent>")
    g.add_argument("--folder", default="", metavar="PATH",
                   help="the roadmap's folder under the active directory when it is nested, e.g. "
                        "RepresentationTheory/CompactGroups (default: Name)")
    g.add_argument("--round-head", default="", metavar="COMMIT",
                   help="with --base, for a round that answers a review on a pull request: the commit the round "
                        "began from. What the pull request held there in its other roadmap folders is no change "
                        "outside the folder, and what was changed in them since is listed (not under "
                        "`--supplier-gaps add`; without --base it does nothing)")
    g.add_argument("--build", action="store_true", help="also run the configured targeted build")
    g.add_argument("--supplier-gaps", default="", choices=["", *config.SUPPLIER_GAP_MODES],
                   help="the `[roadmap] supplier_gaps` mode to check in (default: the configuration's): the port of a "
                        "package accepted under another mode passes the mode it was accepted in")
    g.add_argument("--json", action="store_true")
    g.add_argument("--out", default="")
    g.add_argument("--depcheck", default="", metavar="README", help="only the dependency check of this README")
    g.add_argument("--movable", action="store_true",
                   help="with --depcheck: check a roadmap listed above one of its suppliers as moved right after the "
                        "last of them (the worker moves it so when it submits), unless a consumer of it comes earlier")
    g.add_argument("--candidate", default="", metavar="PATH",
                   help="the dependency check of a roadmap that may not be in the merge order yet (a design): its "
                        "README (or a folder holding README.md or design/README.md); when the order does not list it, "
                        "it is placed right after its last supplier for the check")
    g.add_argument("--sections", default="", metavar="README",
                   help="only the content repository's section check of this README: in place when it lies in a "
                        "content worktree that has the script (against the merge base with --base), else written "
                        "over a throwaway clone of the --content checkout and checked against its head")
    g.add_argument("--name", "--only", dest="name", default="")
    g.add_argument("--order", default="", help="merge-order file (default: the configured one)")
    g.add_argument("--content", default="", metavar="PATH",
                   help="a checkout of the content repository whose origin/<branch> says which roadmaps are on main "
                        "(never upward suppliers); default: the worktree itself, none with --depcheck/--candidate")
    g.add_argument("--pr", type=int, default=0,
                   help="the open pull request that carries the roadmap, for the cycles through other open pull "
                        "requests (default: the only open one that carries it, else none); the section check "
                        "never reads a roadmap at its head")

    sg = sub.add_parser("signs", help="the citations of other roadmaps on a README's *Needs:* lines and in its "
                                      "Dependencies paragraphs that the content repository's reader drops, each with "
                                      "its corrected form, and notes on possible shorthands (exit 1 when there is a "
                                      "problem, 4 when a file cannot be read; notes never count)")
    sg.add_argument("readme", metavar="README", help="a roadmap's README.md")
    sg.add_argument("--names", default="", metavar="FILE",
                    help="the roadmaps a citation can name, one per line (default: those on main and in the open "
                         "roadmap pull requests, from this host's index)")
    sg.add_argument("--own", default="", metavar="NAME", help="the README's own roadmap (default: its folder's name)")

    fp = sub.add_parser("fingerprints", help="the content repository's fingerprint-change check of roadmap pull "
                                             "requests, run with main's script on each one's merge with its base, and "
                                             "the record file classifying the changes: shown, and written with --kinds "
                                             "--yes")
    fp.add_argument("--pr", type=int, default=0, help="one pull request: each roadmap's transitions with their state, "
                                                      "its own record file, stale entries and problems")
    fp.add_argument("--prs", default="", metavar="N,M,...", help="several pull requests: one line of counts each")
    fp.add_argument("--json", action="store_true")
    fp.add_argument("--kinds", default="", metavar="FILE",
                    help="TOML of [[section]] key/from_fp/to_fp/kind/note entries (one change each) and [[roadmap]] "
                         "roadmap/sections/digest/kind/note entries (the set the check prints that digest for), "
                         "optionally head = SHA, a person's or a classifying agent's: the record built from it, the "
                         "kinds of the present record carried where the check bears them out, printed with its diff "
                         "(written only with --yes)")
    fp.add_argument("--template", default="", metavar="FILE",
                    help="with --pr: write a kinds file to the new FILE, one [[section]] entry with an empty kind for "
                         "each change nothing classifies, and each roadmap's [[roadmap]] entry commented out")
    fp.add_argument("--note", default="", help="with --kinds: the note of a supplied kind whose entry has none")
    fp.add_argument("--roadmap-entries", nargs="?", const="*", default="", metavar="NAMES",
                    help="with --kinds: one [[roadmap]] entry for each roadmap named (comma list; bare: every roadmap) "
                         "whose transitions no [[section]] entry names all have one kind (default: [[section]] "
                         "entries only)")
    fp.add_argument("--partial", action="store_true",
                    help="with --kinds: write the record although transitions stay unclassified")
    fp.add_argument("--yes", action="store_true",
                    help="with --kinds: commit the record on the pull request's branch, check its merge again and push "
                         "with a lease on the head read (default: print only)")

    m = sub.add_parser("merge-order", help="refresh the merge-order chain in every open roadmap pull request")
    m.add_argument("--list", action="store_true")
    m.add_argument("--pr", type=int, default=0)

    sm = sub.add_parser("summary", help="write the summary block that opens a roadmap pull request's description: "
                        "of the roadmap when the pull request adds it, of the change when it revises one")
    sm.add_argument("--pr", type=int, action="append", default=[], help="a pull request (repeatable); a block "
                    "of the wrong kind is rewritten and a missing one written")
    sm.add_argument("--all", action="store_true", help="every open pull request with a summary block: rewrite "
                    "the blocks of the wrong kind")
    sm.add_argument("--missing", action="store_true", help="with --all: also write a block where there is none")
    sm.add_argument("--force", action="store_true", help="rewrite a block of the right kind too")
    sm.add_argument("--list", action="store_true", help="say what would be written; run no agent")
    sm.add_argument("--agent", choices=["claude", "codex"], default="claude")
    sm.add_argument("--model", default="", help="default: the configured model of the agent")

    lo = sub.add_parser("layout", help="move a roadmap README's scope and supplier contracts to the end, as a pure "
                                       "reordering of its sections: a local README, or the READMEs of open pull "
                                       "requests (a dry run unless --yes)")
    lo.add_argument("readme", nargs="?", default="", help="a README.md to reorder (rewritten with --write)")
    lo.add_argument("--write", action="store_true", help="with a README: rewrite the file")
    lo.add_argument("--pr", type=int, action="append", default=[], help="a pull request (repeatable; in this order)")
    lo.add_argument("--author", action="append", default=[], metavar="LOGIN",
                    help="every open roadmap pull request of this author (repeatable)")
    lo.add_argument("--pool", "--all-mine", dest="pool", action="store_true",
                    help="every open roadmap pull request of the authors in [roadmap] pool")
    lo.add_argument("--accepted-only", action="store_true",
                    help="only the pull requests that carry the AI review label ([prreview] label)")
    lo.add_argument("--pace", type=float, default=2.0, metavar="SECONDS", help="pause between two pushes (default 2)")
    lo.add_argument("--limit", type=int, default=0, help="push to at most this many pull requests (0: all)")
    lo.add_argument("--yes", action="store_true", help="push and post the notes (default: a dry run)")
    lo.add_argument("--ask", action="store_true",
                    help="do not push: suggest to the author, in one comment, to bring the READMEs into the README "
                         "layout, with the AI review's label off meanwhile (for pull requests outside the pool)")
    lo.add_argument("--others", action="store_true",
                    help="with --ask: every open roadmap pull request of an author outside the pool")
    lo.add_argument("--needs", default="", metavar="KINDS",
                    help="with --ask: what to ask for, of overview,sections,order (default: all three)")
    lo.add_argument("--again", action="store_true",
                    help="with --ask: also a pull request already asked, or one whose author declined")
    lo.add_argument("--withdraw", action="store_true",
                    help="with --ask and --pr: take the suggestion back (the author replied that the README stays as "
                         "it is); the label then follows the reviews again, and the suggestion is not made again")

    ov = sub.add_parser("overview", help="rewrite the opening of the READMEs of open roadmap pull requests as a "
                                         "readable overview, with the sections in the new order; checked "
                                         "mechanically, the AI acceptance kept (proposals only unless --yes)")
    ov.add_argument("--pr", type=int, action="append", default=[], help="a pull request (repeatable; in this order)")
    ov.add_argument("--author", action="append", default=[], metavar="LOGIN",
                    help="every open roadmap pull request of this author (repeatable)")
    ov.add_argument("--pool", "--all-mine", dest="pool", action="store_true",
                    help="every open roadmap pull request of the authors in [roadmap] pool")
    ov.add_argument("--accepted-only", action="store_true",
                    help="only the pull requests that carry the AI review label ([prreview] label)")
    ov.add_argument("--pace", type=float, default=2.0, metavar="SECONDS", help="pause between two pushes (default 2)")
    ov.add_argument("--limit", type=int, default=0, help="push to at most this many pull requests (0: all)")
    ov.add_argument("--list", action="store_true", help="say which READMEs would be rewritten; run no agent")
    ov.add_argument("--force", action="store_true", help="also a pull request that carries an overview record")
    ov.add_argument("--agent", choices=["claude", "codex"], default="claude")
    ov.add_argument("--model", default="", help="default: the configured model of the agent")
    ov.add_argument("--no-check", action="store_true",
                    help="do not have a second agent read each new opening against the rest of its README")
    ov.add_argument("--check-agent", choices=["claude", "codex"], default="",
                    help="the agent that reads the opening (default: the writer's)")
    ov.add_argument("--check-model", default="", help="its model (default: the writer's, or the configured model of the reader's family when "
                                                               "--check-agent names the other one; a review model is better)")
    ov.add_argument("--yes", action="store_true", help="push the checked READMEs and post the notes (default: "
                                                       "propose only, into the state directory)")

    rr = sub.add_parser("reformat-reviews", help="rebuild the latest AI review of each roadmap folder of the open "
                                                 "roadmap pull requests in the posted layout, without a model and "
                                                 "without changing what it says (a dry run unless --yes)")
    rr.add_argument("--pr", type=int, action="append", default=[], help="only this pull request (repeatable)")
    rr.add_argument("--login", action="append", default=[], metavar="LOGIN",
                    help="also rebuild reviews this login posted (repeatable; the token must be allowed to edit them)")
    rr.add_argument("--pace", type=float, default=1.0, metavar="SECONDS", help="pause between two edits (default 1)")
    rr.add_argument("--limit", type=int, default=0, help="edit at most this many comments (0: all)")
    rr.add_argument("--yes", action="store_true", help="edit the comments (default: a dry run)")

    s = sub.add_parser("sources", help="fetch a legal source, check a manifest, classify a URL, cache a manifest's "
                                       "texts, OCR a scan, render a needs-references request")
    s.add_argument("action", choices=["fetch", "check", "classify", "cache", "ocr", "request"])
    s.add_argument("target", help="fetch: DOI, arXiv id, URL, local file or 'Authors, Title, Year'; check/cache: "
                                  "sources.toml; classify: URL; ocr: PDF; request: needs-references.toml")
    s.add_argument("--manifest", default="", help="fetch: record the entry in this sources.toml")
    s.add_argument("--add-only", action="store_true",
                   help="fetch: an entry the manifest has keeps its values (a review adds, never rewrites)")
    s.add_argument("--id", default="", help="fetch: the citation key (default: the manifest's, else derived)")
    s.add_argument("--authors", default="")
    s.add_argument("--title", default="")
    s.add_argument("--year", default="")
    s.add_argument("--locator-scheme", default="", choices=["", *sources.LOCATOR_SCHEMES])
    s.add_argument("--locator", default="")
    s.add_argument("--cited-for", action="append", default=[], help="a README section or target citing it (repeatable)")
    s.add_argument("--licence-class", default="", help="fetch: the class of a URL on a host no list names, once checked")
    s.add_argument("--missing-out", default="", help="fetch: on failure, add a [[missing]] table to this file")
    s.add_argument("--json", action="store_true")
    s.add_argument("--out", default="", help="ocr: write the numbered text here")
    s.add_argument("--job", default="")
    s.add_argument("--roadmap", default="")
    s.add_argument("--post", action="store_true", help="post the request on the job and park it")

    tl = sub.add_parser("tail", help="follow a worker's round log and its current job's agent output")
    tl.add_argument("--worker-id", required=True)
    tl.add_argument("--job", default="", help="follow this job (default: the one the worker started last)")

    sub.add_parser("throttle", help="wait for one of this host's GitHub content-write slots ([worker] writes_per_minute, "
                                    "writes_per_hour), for scripts that write with gh themselves")
    st = sub.add_parser("status", help="the board's jobs by state, with their ages and claimants")
    st.add_argument("--all", action="store_true", help="include done jobs and closed issues")

    r = sub.add_parser("roadmaps", help="the open roadmap pull requests: refresh the index, list, search them, show a "
                                        "file, resolve a README's citations, list their overlaps, list the imports "
                                        "their merge's library pins lack")
    r.add_argument("action", choices=["refresh", "list", "grep", "show", "resolve", "overlaps", "dependency-labels",
                                      "stale-imports"])
    r.add_argument("target", nargs="?", default="", help="grep: a pattern (extended regex); show: a roadmap name; "
                                                         "resolve: a README.md; overlaps: a roadmap name or a "
                                                         "README.md (none: every open pull request)")
    r.add_argument("--fixed", action="store_true", help="grep: the pattern is a fixed string")
    r.add_argument("-i", "--ignore-case", action="store_true")
    r.add_argument("--readme-only", action="store_true")
    r.add_argument("--lean-only", action="store_true")
    r.add_argument("--limit", type=int, default=200, help="grep: at most this many lines")
    r.add_argument("--pr", type=int, default=0,
                   help="show, overlaps: this pull request's copy (show: an aggregate's too); stale-imports: only "
                        "this pull request")
    r.add_argument("--file", default="README.md", choices=["README.md", "Suggested.lean"], help="show: which file")
    r.add_argument("--name", default="", help="resolve, overlaps: the roadmap's own name (default: the README's "
                                              "folder)")
    r.add_argument("--lean", default="", help="resolve: its Suggested.lean (default: beside the README)")
    r.add_argument("--packages", default="", help="resolve: the pinned Lake packages (default: the host's shared ones)")
    r.add_argument("--out", default="", help="resolve, overlaps: also write the report here")
    r.add_argument("--yes", action="store_true", help="dependency-labels: write the labels (default: a dry run)")
    r.add_argument("--label", default="", help="dependency-labels: the label (default: [prreview] dependency_label)")
    r.add_argument("--approval-label", default="",
                   help="dependency-labels: the label of an accepted pull request that waits for nothing and "
                        "needs only a human approval (default: [prreview] approval_label; none when empty)")

    u = sub.add_parser("usage", help="the agent runs' token usage on this host, summed by lane, job, agent, ...")
    u.add_argument("--worker-id", default="", help="only this worker's runs")
    u.add_argument("--by", choices=usage_mod.GROUPS, default="lane")
    u.add_argument("--since", default="", help="only runs at or after this UTC date or time (2026-10-21)")
    u.add_argument("--json", action="store_true")

    b = sub.add_parser("board", help="board maintenance for the bot or a maintainer (dry run unless --yes)")
    b.add_argument("action", choices=["intake", "references", "sync", "stale", "import-explorer", "errata",
                                             "resume"])
    b.add_argument("step", nargs="?", default="", help="errata: seed (an errata job per roadmap not yet covered)")
    b.add_argument("--pr", type=int, default=0,
                   help="intake: only this submission pull request; sync --reviews-only: only this pull request of "
                        "the content repository (its review label, superseded and new rounds), done by the full "
                        "pass that holds the reviews lock when one does")
    b.add_argument("--from", dest="source", default="", help="import-explorer: a checkout of CBirkbeck/tauceti-explorer")
    b.add_argument("--kinds", default="", help="import-explorer: package,design,target (default: all)")
    b.add_argument("--names", default="", help="import-explorer: only these roadmaps (comma list); resume: the roadmaps whose last "
                                                  "finished job released nothing")
    b.add_argument("--limit", type=int, default=0, help="errata seed: at most this many jobs per run (0: all)")
    b.add_argument("--yes", action="store_true")
    b.add_argument("--release", action="store_true")
    b.add_argument("--reviews-only", action="store_true",
                   help="sync: only the pull-request reviews (the review label, superseded and new rounds), "
                        "without the board lock; safe beside a running intake")
    b.add_argument("--wait-lock", type=int, default=0, metavar="SECONDS",
                   help="sync --reviews-only: wait up to this long for the reviews lock when another run holds it, "
                        "instead of leaving the step to that run (for a run whose token can label the content "
                        "repository, beside hosted runs whose token cannot); with --pr, how long to wait for the step "
                        "to be done (default 960, longer than the lease of a full pass that died lasts)")
    b.add_argument("--prune-order", action="store_true",
                   help="sync: first remove from the merge order every roadmap on the content repository's main "
                        "(dry run unless --yes)")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    handlers = {"doctor": doctor, "targets": targets, "work": work, "gate": gate, "merge-order": merge_order,
                "summary": summary_cmd, "sources": sources_cmd, "board": board_cmd, "tail": tail_cmd, "status": status_cmd,
                "usage": usage_cmd, "roadmaps": roadmaps_cmd, "throttle": throttle_cmd, "layout": layout_cmd,
                "reformat-reviews": reformat_reviews_cmd, "overview": overview_cmd, "signs": signs_cmd,
                "fingerprints": fingerprints_cmd}
    try:
        return handlers[args.command](args)
    except GHRateLimited as exc:
        print(f"GitHub: rate limited: {exc}", file=sys.stderr)
        return ROUND_EXIT["github-limited"]
    except GHHalt as exc:
        print(f"GitHub: halted: {exc}", file=sys.stderr)
        return ROUND_EXIT["halted"]
    except GHError as exc:
        print(f"GitHub: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

