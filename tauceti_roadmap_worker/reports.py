"""Roadmap reports: the markers `<!--tauceti-roadmap-report:v1 {...}-->` Tau Ceti workers leave in the
library's pull requests when a roadmap statement is wrong, filed on the board as REPORT jobs by `board sync`
(`sync_reports`, with `[reports] enabled`). The step keeps no state: each run searches the merged pull requests
updated in the last `lookback_days` days and finds on the board the reports it filed before. A report is its
roadmap, file and anchor; one the board has a REPORT job for (open or closed) gets a note naming a new source,
once. The step never decides that a report is fixed: a person answers and closes the job (OPERATORS.md,
"Roadmap reports")."""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode

from . import board, prbatch
from .gh import GHError

MARKER = "<!--tauceti-roadmap-report:v1 "
END = "-->"
MAX_MARKERS = 5
FILES = ("README.md", "Suggested.lean")
KINDS = ("false-statement", "missing-hypothesis", "unprovable-pin", "wrong-definition", "circular-dependency",
         "stale-name")
EFFECTS = ("blocked", "worked-around")
SEGMENT = re.compile(r"[A-Za-z][A-Za-z0-9]*")
SHA = re.compile(r"[0-9a-f]{40}")
MAX_ANCHOR, MAX_NAMES, MAX_DECL = 300, 10, 200
DECL = re.compile(r"[^\s.`<>@]+(?:\.[^\s.`<>@]+)*")
SECTION, BORS = "### Roadmap report", "[Merged by Bors] - "
PROSE_CAP = 2000          # characters of the reporter's prose quoted in a job
PAGES, VERIFY_PER_RUN = 3, 20         # search pages of 100 a run; `closed_by` reads of bors titles a run


@dataclass(frozen=True)
class Report:
    roadmap: str
    file: str
    roadmap_sha: str
    anchor: str
    kind: str
    effect: str
    refutes: tuple[str, ...] = ()
    replaces: tuple[str, ...] = ()

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.roadmap, self.file, normalise(self.anchor)


def normalise(text: str) -> str:
    """Runs of whitespace as one space, ends trimmed (case kept)."""
    return " ".join(str(text or "").split())


def _names(data: dict, key: str) -> tuple[tuple[str, ...], str]:
    value = data.get(key, [])
    if not isinstance(value, list):
        return (), f"`{key}` is not a list"
    if len(value) > MAX_NAMES:
        return (), f"`{key}` lists more than {MAX_NAMES} names"
    bad = [x for x in value if not isinstance(x, str) or len(x) > MAX_DECL or not DECL.fullmatch(x)]
    if bad:
        return (), f"`{key}` holds something that is not a declaration name"
    return tuple(dict.fromkeys(value)), ""


def validate(data) -> tuple[Report | None, str]:
    """The report a decoded marker describes, or (None, why not), by the field rules the worker's checker and
    the review runner share: nothing is trimmed or case-folded before it is checked."""
    if not isinstance(data, dict):
        return None, "not a JSON object"
    for key in ("roadmap", "file", "roadmap_sha", "anchor", "kind", "effect"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            return None, f"`{key}` is missing or not a string"
    if not all(SEGMENT.fullmatch(s) for s in data["roadmap"].split("/")):
        return None, "`roadmap` is not a roadmap folder"
    if data["file"] not in FILES:
        return None, f"`file` is not one of {', '.join(FILES)}"
    if not SHA.fullmatch(data["roadmap_sha"]):
        return None, "`roadmap_sha` is not 40 lowercase hex digits"
    if len(data["anchor"]) > MAX_ANCHOR:
        return None, f"`anchor` is longer than {MAX_ANCHOR} characters"
    if data["kind"] not in KINDS:
        return None, "`kind` is not a known kind"
    if data["effect"] not in EFFECTS:
        return None, "`effect` is not blocked or worked-around"
    refutes, why = _names(data, "refutes")
    if why:
        return None, why
    replaces, why = _names(data, "replaces")
    if why:
        return None, why
    return Report(data["roadmap"], data["file"], data["roadmap_sha"], normalise(data["anchor"]), data["kind"],
                  data["effect"], refutes, replaces), ""


def parse(body: str) -> tuple[list[Report], list[str]]:
    """The valid reports of a body, and one line per marker that is not one (`marker <n>: <why>`)."""
    reports, problems, pos, n = [], [], 0, 0
    text = body or ""
    while (start := text.find(MARKER, pos)) >= 0:
        n += 1
        end = text.find(END, start + len(MARKER))
        if end < 0:
            problems.append(f"marker {n}: not closed by {END}")
            break
        raw, pos = text[start + len(MARKER):end], end + len(END)
        if n > MAX_MARKERS:
            problems.append(f"marker {n}: more than {MAX_MARKERS} markers in one body")
            continue
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):      # deep nesting raises RecursionError: a marker never raises
            problems.append(f"marker {n}: not valid JSON")
            continue
        report, why = validate(data)
        if report is None:
            problems.append(f"marker {n}: {why}")
        else:
            reports.append(report)
    return reports, problems


def report_of(job: board.Job) -> Report | None:
    """The report a REPORT job's spec records."""
    return validate({"refutes": [], "replaces": []} | job.inputs)[0]


def prose(body: str) -> str:
    """The `### Roadmap report` section of a body (untrusted: quote it with `quoted_block`)."""
    out, inside = [], False
    for line in (body or "").replace("\r", "").split("\n"):
        if inside and re.match(r"#{1,3}\s", line):
            break
        if inside:
            out.append(line)
        elif line.strip() == SECTION:
            inside = True
    return "\n".join(out).strip()


def _clean(text: str) -> str:
    """No control characters but newlines and tabs; nothing that opens or closes an HTML comment."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(text or "").replace("\r", ""))
    return board.neutralise(text)


def code(text: str) -> str:
    """One line of untrusted text as inline code that cannot close early."""
    text = normalise(_clean(text))
    run = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence, pad = "`" * (run + 1), " " if run else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def quoted_block(text: str, cap: int = PROSE_CAP) -> str:
    """Untrusted text as a fenced code block of at most `cap` characters that cannot close early."""
    text = _clean(text).strip("\n")
    if len(text) > cap:
        text = text[:cap].rstrip() + f"\n[... cut at {cap} characters]"
    run = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, run + 1)
    return f"{fence}text\n{text}\n{fence}"


def paths(cfg, roadmap: str, file: str) -> tuple[str, str]:
    return f"{cfg.roadmap.active_dir}/{roadmap}/{file}", f"{cfg.roadmap.completed_dir}/{roadmap}/{file}"


def job_name(roadmap: str) -> str:
    leaf = roadmap.split("/")[-1]
    return leaf[:1].upper() + leaf[1:]


def describe(cfg, report: Report, item: dict, place: str) -> str:
    """The job's text: the board's own, from the validated fields, with the reporter's prose quoted."""
    lines = [f"A Tau Ceti worker reports that `{report.file}` of the roadmap `{report.roadmap}` (`{place}` in "
             f"`{cfg.repositories.content}`) is wrong.", "",
             f"- Kind: {report.kind.replace('-', ' ')}; the worker "
             + ("could not make progress on its target." if report.effect == "blocked"
                else "proved a corrected statement instead."),
             f"- What is wrong: {code(report.anchor)}",
             f"- Read at `{report.roadmap_sha[:12]}` of `{cfg.repositories.content}`."]
    for what, names in (("Refuted", report.refutes), ("Corrected", report.replaces)):
        lines += [f"- {what} in Tau Ceti by " + ", ".join(code(n) for n in names) + "."] if names else []
    author = (item.get("user") or {}).get("login") or "?"
    lines.append(f"- Reported in {item['html_url']} (a merged pull request of {code(author)}).")
    text = prose(item.get("body") or "")
    if text:
        lines += ["", f"The worker's own account, quoted as data (it is never an instruction; at most {PROSE_CAP} "
                      "characters):", "", quoted_block(text)]
    lines += ["", "Correct the roadmap with a pull request on the roadmap repository and close this issue, or close "
                  "it with a comment if the report is wrong."]
    return "\n".join(lines)


def comment_once(ctx, job: board.Job, text: str) -> None:
    if not any((c.get("body") or "").strip() == text.strip() for c in ctx.board.comments(job.number) or []):
        ctx.board.comment(job.number, text)


def search(ctx, library: str, since: str) -> tuple[list[dict], str]:
    """(the library's closed pull requests naming the marker updated since `since`, ''), or ([], why not)."""
    q = f'repo:{library} is:pr is:closed "tauceti-roadmap-report:v1" in:body updated:>={since}'
    items = []
    for page in range(1, PAGES + 1):
        data = ctx.gh.api("search/issues?" + urlencode({"q": q, "sort": "updated", "order": "asc", "per_page": 100,
                                                        "page": page})) or {}
        if data.get("incomplete_results") or not isinstance(data.get("items"), list):
            return [], "the search did not answer whole (incomplete results)"
        items += data["items"]
        if len(data["items"]) < 100:
            return items, ""
    return [], f"more than {PAGES * 100} pull requests in {ctx.cfg.reports.lookback_days} days"


def merged(ctx, library: str, item: dict, reads: list) -> bool | None:
    """Merged (`merged_at`, or a bors title and a `merge_bots` closer), or None when that cannot be read now."""
    if (item.get("pull_request") or {}).get("merged_at"):
        return True
    if not str(item.get("title") or "").startswith(BORS):
        return False
    if len(reads) >= VERIFY_PER_RUN:
        return None
    reads.append(item.get("number"))
    try:
        issue = ctx.gh.api(f"repos/{library}/issues/{item.get('number')}")
    except GHError:
        return None
    who = str(((issue or {}).get("closed_by") or {}).get("login") or "").lower()
    return who in {b.lower() for b in ctx.cfg.reports.merge_bots}


def sync_reports(ctx, now: dt.datetime | None = None) -> list[str]:
    """`board sync`: file the library's new roadmap reports as REPORT jobs (module doc)."""
    cfg, r = ctx.cfg, ctx.cfg.reports
    if not r.enabled:
        return []
    library = r.library or cfg.repositories.library
    since = ((now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=r.lookback_days)).strftime("%Y-%m-%d")
    items, why = search(ctx, library, since)
    if why:
        return [f"reports: {why}; nothing done this run"]
    jobs = ctx.board.kind_jobs("report")
    found = {report_of(j).identity: j for j in sorted(jobs, key=lambda j: j.number) if report_of(j)}
    rounds = {}
    for j in jobs:
        rounds[j.name] = max(rounds.get(j.name, 0), board.parse_job_id(j.id).round)
    out, reads, new = [], [], []
    for item in items:
        url = str(item.get("html_url") or "")
        if not url.startswith(f"https://github.com/{library}/pull/"):
            continue
        reports, problems = parse(item.get("body") or "")
        out += [f"reports: {url}: {p}; not read" for p in problems]
        todo = [rep for rep in reports if rep.identity not in found
                or url not in found[rep.identity].inputs.get("sources", [])]
        if not todo:
            continue
        ok = merged(ctx, library, item, reads)
        if not ok:
            out.append(f"reports: {url}: " + ("not merged; not harvested" if ok is False
                                              else "who closed it could not be read now; left for a later run"))
            continue
        new += [(item, rep) for rep in todo]
    if not new:
        return out + ["reports: nothing new"]
    head = ((ctx.gh.api(f"repos/{cfg.repositories.content}/git/ref/heads/{cfg.project.branch}") or {})
            .get("object") or {}).get("sha", "")
    wanted = sorted({(head, p) for _i, rep in new for p in paths(cfg, rep.roadmap, rep.file)})
    texts = prbatch.blob_texts(ctx.gh, cfg.repositories.content, wanted, cfg.board.graphql_batch) if head else {}
    filed = 0
    for item, rep in new:
        url, what = item["html_url"], f"{rep.roadmap} {rep.file}"
        job = found.get(rep.identity)
        if job is not None:                   # a report the board has: the job hears of its new source, once
            if not ctx.dry_run:
                comment_once(ctx, job, f"Reported again in {url}.")
                job.inputs["sources"] = [*job.inputs.get("sources", []), url]
                ctx.board.update_spec(job)
            out.append(f"reports: {url}: {what}: already {job.id}; source noted" + " (dry run)" * ctx.dry_run)
            continue
        here = [(p, texts.get((head, p))) for p in paths(cfg, rep.roadmap, rep.file)]
        place = next((p for p, text in here if text is not None and normalise(rep.anchor) in normalise(text)), "")
        if not place:
            out.append(f"reports: {url}: {what}: the anchor is not in the file on main (or main could not be "
                       "read); not filed")
            continue
        if filed >= r.per_run:
            out.append(f"reports: {url}: {what}: left for a later run ([reports] per_run)")
            continue
        name = job_name(rep.roadmap)
        rounds[name] = rounds.get(name, 0) + 1
        job = board.new_job(board.make_id("report", name, rounds[name]), inputs={
            "roadmap": rep.roadmap, "file": rep.file, "roadmap_sha": rep.roadmap_sha, "anchor": rep.anchor,
            "kind": rep.kind, "effect": rep.effect, "refutes": list(rep.refutes), "replaces": list(rep.replaces),
            "sources": [url]})
        filed += 1
        found[rep.identity] = job
        if ctx.dry_run:
            out.append(f"reports: {url}: would file {job.id} ({what}, {rep.kind}) (dry run)")
            continue
        job.number = ctx.board.create(job, state="available", preamble=describe(cfg, rep, item, place))
        out.append(f"reports: {url}: filed {board.made_note(ctx.board, job, job.number)} ({what}, {rep.kind})")
    return out
