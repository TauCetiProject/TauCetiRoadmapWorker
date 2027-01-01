"""A stand-in for the content repository's `.github/scripts/check_fingerprint_changes.py`, for the tests of
`fprecords`: the transitions come from the JSON file `$FAKE_FINGERPRINTS` names (`transitions`: key, from, to,
file, line, reason, remark), and the record files are read and classified as the real check reads them, its
output printed in the real check's words (ten unclassified transitions a roadmap, a `[[section]]` entry each for
a roadmap with ten or fewer, a `[[roadmap]]` entry with a digest for each roadmap). Each run is logged."""

import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time
import tomllib

spec = json.loads(pathlib.Path(os.environ["FAKE_FINGERPRINTS"]).read_text())
base = sys.argv[sys.argv.index("--base") + 1]
root = pathlib.Path(__file__).resolve().parents[2]
folder = root / "goals" / "fingerprint-changes"
RULE = 1
PLACEHOLDER = "editorial or strengthened"
README = "goals/fingerprint-changes/README.md"
FIELDS = {"section": {"key", "from_fp", "to_fp", "fp_rule", "kind", "note"},
          "roadmap": {"roadmap", "kind", "fp_rule", "sections", "digest", "note"}}

files = sorted(p.relative_to(root).as_posix() for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
with open(spec["log"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "records": [f for f in files if f != README],
                          "texts": {f: (root / f).read_text() for f in files if f != README},
                          "look": {p: [os.path.lexists(root / p), os.path.islink(root / p)]
                                   for p in spec.get("look", [])}}) + "\n")
time.sleep(spec.get("sleep", 0))
if spec.get("crash"):
    raise RuntimeError("boom")
if spec.get("own_error"):         # the real check's GoalError: one line on its error output, status 1
    print(f"error: {spec['own_error']}", file=sys.stderr)
    sys.exit(1)
if "raw" in spec:
    sys.stdout.write(spec["raw"])
    sys.exit(spec.get("code", 0))


def rid(c):
    return c["key"].split(".", 1)[0]


def triple(c):
    return c["key"], c["from"], c["to"]


def digest(cs):
    lines = sorted(f"{c['key']} {c['from']} {c['to']}\n" for c in cs)
    return hashlib.sha256((f"fingerprint-rule {RULE}\n" + "".join(lines)).encode()).hexdigest()


had = set(subprocess.run(["git", "-C", str(root), "ls-tree", "-r", "--name-only", base, "--", "goals/fingerprint-changes/"],
                         capture_output=True, text=True, check=True).stdout.split()) - {README}
raw, parsed, problems = {}, {}, []
for rel in files:
    if rel == README:
        continue
    raw[rel] = (root / rel).read_bytes()
    try:
        parsed[rel] = tomllib.loads(raw[rel].decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        problems.append(f"{rel} does not parse: {e}")
for rel, record in parsed.items():
    problems += [f"{rel}: unknown table or key `{k}`: only `[[section]]` and `[[roadmap]]` entries"
                 for k in sorted(set(record) - {"section", "roadmap"})]
    for table in ("section", "roadmap"):
        for n, e in enumerate(record.get(table, []), 1):
            if set(e) - FIELDS[table]:
                problems.append(f"{rel}: [[{table}]] #{n}: has {', '.join(sorted(e))}; wants "
                                f"{', '.join(sorted(FIELDS[table] - {'note'}))} and optionally note")
            elif e.get("kind") == PLACEHOLDER:
                problems.append(f'{rel}: [[{table}]] #{n}: choose its kind: "editorial" or "strengthened"')
            elif e.get("kind") not in ("editorial", "strengthened"):
                problems.append(f"{rel}: [[{table}]] #{n}: kind {e.get('kind')!r} is neither \"editorial\" nor "
                                "\"strengthened\"")
for rel in sorted(had):
    old = subprocess.run(["git", "-C", str(root), "show", f"{base}:{rel}"], capture_output=True, check=True).stdout
    if raw.get(rel) != old:
        problems.append(f"{rel}: the change {'edits' if rel in raw else 'removes'} a record file {base} has; a record "
                        "file is never changed once it has landed")
changes = spec["transitions"]
if problems:
    for p in problems:
        print(f"ERROR: {p}")
    print(f"\ncheck_fingerprint_changes: {len(changes)} sections change fingerprint against {base}; none is read as "
          "classified until the record files are fixed.")
    sys.exit(1)

entries = [((where, t, n), e) for where, record in sorted(parsed.items()) for t in ("section", "roadmap")
           for n, e in enumerate(record.get(t, []), 1) if e.get("fp_rule") == RULE]
used, kinds, by_transition, bulk, rest = set(), {}, {}, {}, {}


def kind_of(found, what):
    used.update(at for at, _e in found)
    named = {e["kind"] for _at, e in found}
    if len(named) > 1:
        problems.append(f"{what} is classified both editorial and strengthened, in "
                        + ", ".join(sorted({at[0] for at, _e in found})))
    return named.pop() if len(named) == 1 else None


for at, e in entries:
    if at[1] == "section":
        by_transition.setdefault((e["key"], e["from_fp"], e["to_fp"]), []).append((at, e))
    else:
        bulk.setdefault((e["roadmap"], e["digest"]), []).append((at, e))
for c in changes:
    found = by_transition.get(triple(c), [])
    kinds[triple(c)] = kind_of(found, f"`{c['key']}` {c['from']} → {c['to']}")
    if not found:
        rest.setdefault(rid(c), []).append(c)
for r, cs in rest.items():
    d = digest(cs)
    found = bulk.get((r, d), [])
    kind = kind_of(found, f"the set of {len(cs)} sections of {r} with digest {d[:12]}…")
    for at, e in found:
        if e["sections"] != len(cs):
            problems.append(f"{at[0]}: the [[roadmap]] entry for {r} says sections = {e['sections']}; its digest is of "
                            f"{len(cs)}")
    for c in cs:
        kinds[triple(c)] = kind
added = set(raw) - had
for at, e in [((where, t, n), e) for where, record in sorted(parsed.items()) for t in ("section", "roadmap")
              for n, e in enumerate(record.get(t, []), 1)]:
    if at[0] in added and at not in used:
        pretty = (f"[[section]] {e.get('key')} {e.get('from_fp')} → {e.get('to_fp')}" if at[1] == "section"
                  else f"[[roadmap]] {e.get('roadmap')} digest {e.get('digest')}")
        problems.append(f"{at[0]}: an entry this change adds classifies nothing in it: {pretty}")
unclassified = [c for c in changes if kinds[triple(c)] is None]
shown, hidden = {}, {}
for c in sorted(unclassified, key=lambda c: (c["file"], c["line"])):
    if shown.get(rid(c), 0) >= 10 and not c.get("remark"):
        hidden[rid(c)] = hidden.get(rid(c), 0) + 1
        continue
    shown[rid(c)] = shown.get(rid(c), 0) + 1
    print(f"UNCLASSIFIED: {c['file']}:{c['line']}: {c['key']}: fp {c['from']} → {c['to']} ({c.get('reason', 'own text')})"
          + (f"; the id now names another section, {c['remark']}" if c.get("remark") else ""))
for r, n in sorted(hidden.items()):
    print(f"UNCLASSIFIED: … and {n} more section{'' if n == 1 else 's'} of {r}")
for p in problems:
    print(f"ERROR: {p}")
if unclassified:
    first = min(rid(c) for c in unclassified)
    print(f"\nTo record them, write a new file, such as goals/fingerprint-changes/{first}-{digest(unclassified)[:8]}.toml, "
          "with these entries, and replace each kind with \"editorial\" if what must be proved is unchanged, or "
          "\"strengthened\" if the section now requires more or lost a result it rested on:")
    by_rid = {}
    for c in unclassified:
        by_rid.setdefault(rid(c), []).append(c)
    for r, cs in sorted(by_rid.items()):
        if len(cs) <= 10:
            for c in cs:
                print(f'\n[[section]]\nkey = "{c["key"]}"\nfrom_fp = "{c["from"]}"\nto_fp = "{c["to"]}"\nfp_rule = {RULE}'
                      f'\nkind = "{PLACEHOLDER}"')
            print(f"\nor, for these {len(cs)} sections of {r} at once:" if len(cs) > 1 else f"\nor, as an entry for {r}:")
        print(f'\n[[roadmap]]\nroadmap = "{r}"\nkind = "{PLACEHOLDER}"\nfp_rule = {RULE}\nsections = {len(cs)}\n'
              f'digest = "{digest(cs)}"')
    print("\nA [[roadmap]] entry covers exactly the sections it was computed for: after adding [[section]] entries for "
          "some of them, run this again for the rest's.")
e, s = (sum(1 for c in changes if kinds[triple(c)] == k) + (spec.get("shift", {}).get(k, 0) if added else 0)
        for k in ("editorial", "strengthened"))
if spec.get("extra"):             # a line of a wording this reader does not know
    print(spec["extra"])
n, r = len(changes), len({rid(c) for c in changes})
print(f"\ncheck_fingerprint_changes: {n} section{'' if n == 1 else 's'} of {r} roadmap{'' if r == 1 else 's'} change "
      f"fingerprint against {base}: {e} editorial, {s} strengthened, {len(unclassified)} unclassified; "
      f"{len(problems)} problem{'' if len(problems) == 1 else 's'} with the record files.")
print("(0 s)")
sys.exit(1 if unclassified or problems else 0)
