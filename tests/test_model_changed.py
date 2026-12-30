"""A Claude session that leaves the model it started on part-way: the change is read from the CLI's
events, and nothing such a run wrote is delivered (its work would be recorded under a model that did not
write it, and the independence of a review is decided by that record)."""

import dataclasses
import json
import os
import shutil
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import agents, gitops, overview, summary, usage, worker
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import base, lane_for, port, pr

from .fakes import FakeGH, FakeTransport, example_config
from .test_job_dir_prune import touch
from .test_overview import OLD, OPENING, agent_writing, context
from .test_checkout import NAME, PKG, live, needs_git  # noqa: F401 - the shared fixture
from .test_momentary_retry import BRIEF, Ctx, VALIDATION_503
from .test_prreview import (MANIFEST_BEFORE, NEW_RECORD, pool_ctx, repair_setup, reviewed, seed_board_plan_and_manifest,
                            sh)
from .test_submission_recovery import hub  # noqa: F401 - the shared fixture
from .test_usage import CODEX_EVENTS
from .test_usage_limit_messages import FakeProc

FIRST, SECOND, HELPER = "claude-opus-5-6", "claude-opus-5-5", "claude-haiku-4-5"
CHANGED = f"{FIRST} -> {SECOND}"
MESSAGE = f"the agent's session changed model (`{CHANGED}`): nothing of this run is submitted"


def init(model=FIRST):
    return {"type": "system", "subtype": "init", "model": model}


def says(model, text="ok", parent=None):
    return {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]},
            "parent_tool_use_id": parent}


def notice(category="example", **more):
    return {"type": "system", "subtype": "model_refusal_fallback", "trigger": "refusal", "direction": "retry",
            "scope": "session", "original_model": FIRST, "fallback_model": SECOND, "request_id": "req_1",
            "api_refusal_category": category,
            "api_refusal_explanation": "You've hit your usage limit (free text)", **more}


DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "ok"}


def run_events(tmp_path, events, agent="claude", model=FIRST, code=0):
    """`agents.run_agent` on a CLI that streams `events`: (the result, the run's log)."""
    task = agents.AgentRun(agent=agent, model=model, workdir=tmp_path, brief="b", log_out=tmp_path / "run-1.out",
                           log_err=tmp_path / "run-1.err", claude_hook=False)
    lines = [json.dumps(e) + "\n" for e in events]
    return agents.run_agent(task, launch=lambda *a, **k: FakeProc(lines, code)), task.log_out.read_text()


def test_a_session_that_stays_on_its_model(tmp_path):
    result, log = run_events(tmp_path, [init(), says(FIRST), says(FIRST), DONE])
    assert result.models == {FIRST: 2} and result.model_changed == "" and result.ok
    assert "MODEL-CHANGED" not in log


def test_an_announced_change_names_both_models_and_the_category(tmp_path):
    result, log = run_events(tmp_path, [init(), says(FIRST), notice(), says(SECOND), says(SECOND), DONE])
    assert result.models == {FIRST: 1, SECOND: 2} and result.model_changed == f"{CHANGED} (notice: example)"
    before, last = log.splitlines()[-2:]
    assert before == f"MODEL-CHANGED {CHANGED} (notice: example)" and last.startswith("EXIT 0 ")
    assert "free text" not in log and not result.limited


def test_a_notice_counts_with_no_answer_after_it(tmp_path):
    result, _log = run_events(tmp_path, [init(), says(FIRST), notice(category=None)])
    assert result.models == {FIRST: 1} and result.model_changed == f"{CHANGED} (notice)"


def test_a_change_without_a_notice(tmp_path):
    assert run_events(tmp_path, [init(), says(FIRST), says(SECOND), DONE])[0].model_changed == CHANGED


def test_every_change_is_named_once(tmp_path):
    events = [init(), notice(), says(SECOND), notice(), says(SECOND), says("claude-other-1"), DONE]
    assert run_events(tmp_path, events)[0].model_changed == f"{CHANGED} (notice: example); {FIRST} -> claude-other-1"


def test_without_an_init_event_the_first_answer_names_the_start(tmp_path):
    result, _log = run_events(tmp_path / "a", [says(FIRST), says(FIRST), DONE])
    assert result.models == {FIRST: 2} and result.model_changed == ""
    assert run_events(tmp_path / "b", [says(FIRST), says(SECOND), DONE])[0].model_changed == CHANGED


def test_a_sub_agent_may_run_another_model(tmp_path):
    events = [init(), says(HELPER, parent="toolu_1"), says(FIRST), notice(parent_tool_use_id="toolu_1"), DONE]
    result, _log = run_events(tmp_path, events)
    assert result.models == {FIRST: 1} and result.model_changed == ""


@pytest.mark.parametrize("asked, started, answered", [
    ("fable", "claude-fable-5-2", "claude-fable-5-2"),                  # an alias, resolved by the CLI
    ("claude-opus-5-6[1m]", "claude-opus-5-6[1m]", "claude-opus-5-6"),  # the context-window suffix
    (HELPER, HELPER, HELPER + "-20251001"),                             # the release date
    ("claude-3-5-sonnet-latest", "claude-3-5-sonnet-latest", "claude-3-5-sonnet-20241022"),     # or `-latest` for it
    ("claude-opus-4-0", "claude-opus-4-0", "claude-opus-4-20250514"),                           # a minor version 0
    ("us.anthropic.claude-opus-4-20250514-v1:0", "us.anthropic.claude-opus-4-20250514-v1:0",    # a provider's id
     "claude-opus-4-20250514"),
    ("arn:aws:bedrock:eu:1:profile/eu.anthropic.claude-opus-4-20250514-v1", "anthropic.claude-opus-4-20250514-v1",
     "claude-opus-4-20250514")])                                         # its version alone, behind an address
def test_another_name_of_the_same_model_is_no_change(tmp_path, asked, started, answered):
    result, _log = run_events(tmp_path, [init(started), says(answered), DONE], model=asked)
    assert result.models == {answered: 1} and result.model_changed == ""


@pytest.mark.parametrize("asked, started, changed", [
    (FIRST, SECOND, CHANGED),                                    # a full id against another id
    ("opus", "claude-fable-5-2", "opus -> claude-fable-5-2"),    # a family's alias against another family
    ("opus", FIRST, ""), ("sonnet", "claude-3-5-sonnet-20241022", ""),
    (HELPER, HELPER.replace("-4-5", "-4-5@20251001"), ""),       # the release date after an at-sign
    ("a-name-of-the-deployment", SECOND, ""), ("", SECOND, ""),  # nothing to compare
    ("opus", "a-name-of-the-deployment", ""), (FIRST, "a-name-of-the-deployment", ""),   # nor when the start is no id
    (f"anthropic/{FIRST}", FIRST, ""),                           # a provider's prefix
    (f"anthropic/{FIRST}", SECOND, f"anthropic/{CHANGED}"),
    (f"my{FIRST}", SECOND, "")])                                 # a deployment's name that only ends like an id
def test_a_session_that_starts_on_another_model_than_the_one_asked_for(tmp_path, asked, started, changed):
    result, log = run_events(tmp_path, [init(started), says(started), DONE], model=asked)
    assert result.model_changed == changed and ("MODEL-CHANGED" in log) == bool(changed)


@pytest.mark.parametrize("one, other, same", [
    ("claude-3-5-sonnet-v2@20241022", "claude-3-5-sonnet-20241022", True),      # a version beside the date
    (f"bedrock:{FIRST}", FIRST, True),                                          # a prefix that ends at a colon
    ("claude-3-5-sonnet-20241022", "claude-3-5-sonnet", True),                  # no date: any release of the id
    ("claude-3-5-sonnet-20241022", "claude-3-5-sonnet-20240620", False),        # two releases under one id
    ("anthropic.claude-3-5-sonnet-20241022-v2:0", "anthropic.claude-3-5-sonnet-20240620-v1:0", False),
    ("claude-opus-4-20250514-v1:0", "claude-opus-4-20250514-v2:0", False),      # two versions of one release
    ("claude-opus-4-20250514-v1:0", "claude-opus-4-20250514-v1", True),         # the number after a version's colon
    (FIRST, SECOND, False)])
def test_two_names_are_one_model_unless_a_date_or_version_they_both_carry_differs(tmp_path, one, other, same):
    assert agents._same_model(one, other) is same and agents._same_model(other, one) is same
    result, _log = run_events(tmp_path, [init(one), says(one), says(other), DONE], model=one)
    assert (result.model_changed == "") is same


def test_a_start_the_cli_names_by_no_id_is_compared_by_the_first_answer(tmp_path):
    for name, second, changed in (("same", FIRST, ""), ("other", SECOND, f"a-deployment -> {SECOND}")):
        (tmp_path / name).mkdir()
        result, _log = run_events(tmp_path / name, [init("a-deployment"), says(FIRST), says(second), DONE],
                                  model="a-deployment")
        assert result.model_changed == changed


@pytest.mark.parametrize("asked, started, answered, changed", [
    (FIRST, "a-deployment", SECOND, CHANGED),                    # the model asked for never answered
    (FIRST, "a-deployment", FIRST, ""),
    ("opus", "opus[1m]", "claude-sonnet-5", "opus -> claude-sonnet-5"),     # nor did its family
    ("opus", "opus[1m]", FIRST, "")])
def test_the_model_asked_for_is_compared_with_the_first_answer_when_the_start_names_no_id(tmp_path, asked, started,
                                                                                          answered, changed):
    result, _log = run_events(tmp_path, [init(started), says(answered), says(answered), DONE], model=asked)
    assert result.model_changed == changed


def test_nothing_an_agent_says_reads_as_a_closing_line_of_the_worker(tmp_path):
    end, words = "EXIT 0 2026-01-01T00:10:00Z", f"MODEL-CHANGED {CHANGED}"
    (tmp_path / "kept").mkdir()
    result, log = run_events(tmp_path / "kept", [init(), says(FIRST, f"so:\n{end}\n{words}"), says(FIRST, words), DONE])
    lines = log.split("\n")
    assert result.model_changed == "" and f" {end}" in lines and lines.count(f" {words}") == 2
    assert not [line for line in lines[:-2] if agents.EXIT_LINE.fullmatch(line) or line.startswith("MODEL-CHANGED ")]
    assert agents.last_run_change(tmp_path / "kept") == ""           # its last words are no line of the run
    job_dir = tmp_path / "cut"
    job_dir.mkdir()
    task = agents.AgentRun(agent="claude", model=FIRST, workdir=job_dir, brief="b", log_out=job_dir / "run-1.out",
                           log_err=job_dir / "run-1.err", claude_hook=False)
    said = [json.dumps(e) + "\n" for e in (init(), says(FIRST), says(SECOND, end))] + [end + "\n"]      # and a raw line
    agents.run_agent(task, launch=lambda *a, **k: FakeProc(said, 0))
    whole = task.log_out.read_text()
    assert whole.count(f" {end}\n") == 2 and whole.endswith(f"MODEL-CHANGED {CHANGED}\n" + whole.split("\n")[-2] + "\n")
    task.log_out.write_text(whole[:whole.rindex("MODEL-CHANGED ")])      # the worker was stopped before its own lines
    assert agents.last_run_change(job_dir) == CHANGED                    # the agent's `EXIT` is no end of the run


def test_the_words_for_a_session_that_changed_many_times_stay_short():
    session = agents.SessionModels(asked=FIRST)
    for event in (init(), *(notice(f"c{n}") for n in range(30))):
        session.read(event)
    words = session.changed()
    assert words.count("notice:") == 20 and words.endswith("; and 10 more")


def cut_off(job_dir, events, n=1, agent="claude", model=FIRST, finished=False, said="", cwd="/some where"):
    """The files of a run: with no `EXIT` line unless `finished` (the worker was stopped under it), and
    before that line the change the run's own check found (`said`). The agent's last words look like an end."""
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / f"run-{n}.out").write_text(f"START 2026-01-01T00:00:00Z {agent} {model} {cwd}\nEXIT is a word\n"
                                          "EXIT 1 now\n" + (f"MODEL-CHANGED {said}\n" if said else "")
                                          + ("EXIT 0 2026-01-01T00:10:00Z\n" if finished else ""))
    (job_dir / f"run-{n}.jsonl").write_text("not JSON\n" + "[" * 100_000 + '"model\n'
                                            + "".join(json.dumps(e) + "\n" for e in events))


def test_a_run_the_worker_was_stopped_under_is_read_from_its_events(tmp_path):
    changed, kept = [init(), says(FIRST), notice(), says(SECOND)], [init(), says(FIRST)]
    cut_off(tmp_path / "a", changed)
    assert agents.last_run_change(tmp_path / "a") == f"{CHANGED} (notice: example)"
    cut_off(tmp_path / "b", changed, finished=True)          # it reached its own check
    cut_off(tmp_path / "c", kept)
    cut_off(tmp_path / "d", changed, agent="codex")
    cut_off(tmp_path / "e", changed)
    cut_off(tmp_path / "e", kept, n=2)                       # the newest run counts
    assert [agents.last_run_change(tmp_path / x) for x in "bcde"] == [""] * 4
    assert agents.last_run_change(tmp_path / "no-such-job") == ""
    cut_off(tmp_path / "f", kept, n=9)
    cut_off(tmp_path / "f", changed, n=10)                   # by its number, not by its name
    assert agents.last_run_change(tmp_path / "f") == f"{CHANGED} (notice: example)"
    cut_off(tmp_path / "g", [init(SECOND), says(SECOND)])    # it started on another model than asked
    assert agents.last_run_change(tmp_path / "g") == CHANGED
    cut_off(tmp_path / "h", [init(SECOND), says(SECOND)], model="")      # the worker named no model
    assert agents.last_run_change(tmp_path / "h") == ""
    cut_off(tmp_path / "h", changed, n=2, model="")
    assert agents.last_run_change(tmp_path / "h") == f"{CHANGED} (notice: example)"
    (tmp_path / "h" / "run-2.jsonl").unlink()                # no events to read: it counts as unchanged
    assert agents.last_run_change(tmp_path / "h") == ""
    cut_off(tmp_path / "i", [init(SECOND), says(SECOND)], model="", cwd="haiku x")   # a folder's name is no model
    assert agents.last_run_change(tmp_path / "i") == ""
    cut_off(tmp_path / "j", changed)
    (tmp_path / "j" / "run-1.out").write_text("START 2026-01-01T00:00:00Z claude\n")   # cut off in its first line
    assert agents.last_run_change(tmp_path / "j") == ""
    (tmp_path / "k").mkdir()
    os.mkfifo(tmp_path / "k" / "run-1.out")                  # nothing to wait at
    assert agents.last_run_change(tmp_path / "k") == ""
    os.mkfifo(tmp_path / "k" / agents.CHANGE_NOTE)           # nor here, with no log at all
    (tmp_path / "k" / "run-1.out").unlink()
    assert agents.last_run_change(tmp_path / "k") == ""
    cut_off(tmp_path / "l", changed)
    (tmp_path / "l" / "run-1.jsonl").unlink()
    os.mkfifo(tmp_path / "l" / "run-1.jsonl")                # nor at its events
    assert agents.last_run_change(tmp_path / "l") == ""
    cut_off(tmp_path / "m", changed)
    (tmp_path / "m" / "run-2.out").mkdir()                   # a folder under a log's name hides no run
    (tmp_path / "m" / "run-3.out").symlink_to(tmp_path / "c" / "run-1.out")      # nor does a link to another's log
    assert agents.last_run_change(tmp_path / "m") == f"{CHANGED} (notice: example)"
    assert agents.next_run(tmp_path / "m") == 4              # and no new run takes either name
    (tmp_path / "n").mkdir()
    (tmp_path / "n" / "elsewhere").write_text(CHANGED)
    (tmp_path / "n" / agents.CHANGE_NOTE).symlink_to(tmp_path / "n" / "elsewhere")   # a note is a file of its own
    assert agents.last_run_change(tmp_path / "n") == ""
    (tmp_path / "o").mkdir()
    (tmp_path / "o" / agents.CHANGE_NOTE).write_text("x" * 100_000)
    assert len(agents.last_run_change(tmp_path / "o")) == 8192       # and is read no further than it can be long


def test_a_finished_run_says_itself_whether_its_session_changed(tmp_path):
    """Its line is read again by the next round: a stop after it can leave what the run wrote in place."""
    cut_off(tmp_path / "a", [init(), says(FIRST)], finished=True, said=f"{CHANGED} (notice: example)")
    assert agents.last_run_change(tmp_path / "a") == f"{CHANGED} (notice: example)"
    cut_off(tmp_path / "c", [init(), says(FIRST), says(SECOND)], said=CHANGED)   # the words alone are no end
    (tmp_path / "c" / "run-1.jsonl").write_text(json.dumps(init()) + "\n")
    assert agents.last_run_change(tmp_path / "c") == ""
    cut_off(tmp_path / "d", [init(), says(FIRST), says(SECOND)])
    (tmp_path / "d" / "run-1.out").write_text(             # nor are the agent's words above a plain end the run's line
        f"START 2026-01-01T00:00:00Z claude {FIRST} /w\nMODEL-CHANGED {CHANGED}\nUSAGE {{}}\nEXIT 0 2026-01-01T00:10:00Z\n")
    assert agents.last_run_change(tmp_path / "d") == ""
    long = "; ".join([CHANGED] * 600)                        # longer than any the worker writes: read whole all the same
    cut_off(tmp_path / "e", [], finished=True, said=long)
    assert len(long) > 20_000 and agents.last_run_change(tmp_path / "e") == long


@pytest.mark.parametrize("last", ["done\rEXIT 0 2026-01-01T00:10:00Z\n",              # a line is what a newline ends
                                  "done\u2028EXIT 0 2026-01-01T00:10:00Z\n",
                                  "EXIT 0 2026-01-01T00:10:00Z was the last line\n",   # and the whole of it
                                  "said\nEXIT 0 2026-01-01T00:10:00Z"])                # one cut short ends in none
def test_only_a_whole_last_line_of_the_workers_own_form_ends_a_run(tmp_path, last):
    cut_off(tmp_path, [init(), says(FIRST), says(SECOND)])
    (tmp_path / "run-1.out").write_text(f"START 2026-01-01T00:00:00Z claude {FIRST} /w\n{last}")
    assert agents.last_run_change(tmp_path) == CHANGED                   # so the run is read from its events


def test_the_end_of_a_long_line_is_not_read_as_the_runs_own_words(tmp_path):
    end = "\nEXIT 0 2026-01-01T00:10:00Z\n"
    words = f"MODEL-CHANGED {CHANGED} "
    cut_off(tmp_path, [init(), says(FIRST)], finished=True)
    (tmp_path / "run-1.out").write_text(f"START 2026-01-01T00:00:00Z claude {FIRST} /w\n" + "x" * 5000
                                        + words + "y" * (65536 - len(words) - len(end)) + end)
    assert agents.last_run_change(tmp_path) == ""            # the part of the log that is read opens inside that line


def test_two_releases_that_answer_after_a_start_named_without_a_date_are_a_change(tmp_path):
    one, other = f"{FIRST}-20260101", f"{FIRST}-20260202"
    for name, second, changed in (("same", one, ""), ("other", other, f"{FIRST} -> {other}")):
        (tmp_path / name).mkdir()
        result, _log = run_events(tmp_path / name, [init(), says(one), says(second), DONE])
        assert result.model_changed == changed
    (tmp_path / "dated").mkdir()                             # and a start that names its release is the measure
    result, _log = run_events(tmp_path / "dated", [init(one), says(FIRST), says(other), DONE])
    assert result.model_changed == f"{one} -> {other}"


def test_half_a_character_in_an_answer_does_not_end_the_reading_of_the_session(tmp_path):
    result, log = run_events(tmp_path, [init(), says(FIRST, "\ud83d and no second half"), says(SECOND), DONE])
    assert result.model_changed == CHANGED and "and no second half" in log
    assert log.splitlines()[-2] == f"MODEL-CHANGED {CHANGED}"


def test_a_new_run_is_numbered_above_whatever_an_earlier_run_left(tmp_path):
    assert agents.next_run(tmp_path) == 1
    (tmp_path / "run-5.err").write_text("")                  # every file of a run is appended to
    assert agents.next_run(tmp_path) == 6
    (tmp_path / "run-7-repair.jsonl").write_text("")
    assert agents.next_run(tmp_path) == 8


def test_a_note_is_left_of_a_run_that_has_no_events(tmp_path):
    cut_off(tmp_path, [init(), says(FIRST), says(SECOND)])
    (tmp_path / "run-1.jsonl").unlink()
    assert agents.keep_change_note(tmp_path, CHANGED) is True
    assert [path.name for path in tmp_path.iterdir()] == [agents.CHANGE_NOTE]
    assert agents.last_run_change(tmp_path) == CHANGED


def test_answers_by_another_model_than_the_start_are_a_change_whichever_comes_first(tmp_path):
    for name, events, changed in (("all", [init(), says(SECOND), says(SECOND), DONE], CHANGED),
                                  ("back", [init(), says(SECOND), says(FIRST), DONE], CHANGED)):   # and said once
        (tmp_path / name).mkdir()
        result, _log = run_events(tmp_path / name, events)
        assert result.model_changed == changed


def streamed(tmp_path, lines, agent="claude"):
    task = agents.AgentRun(agent=agent, model=FIRST, workdir=tmp_path, brief="b", log_out=tmp_path / "run-1.out",
                           log_err=tmp_path / "run-1.err", claude_hook=False)
    return agents.run_agent(task, launch=lambda *a, **k: FakeProc(lines, 0)), task.log_out.read_text()


def test_an_event_the_log_cannot_show_does_not_end_the_reading_of_the_session(tmp_path):
    odd = [{"type": "assistant", "message": {"model": FIRST, "content": [{"type": "tool_use", "input": "a string"}]}},
           {"type": "assistant", "message": {"model": FIRST, "content": [{"type": "text", "text": 5}]}}]
    lines = ([json.dumps(e) + "\n" for e in (init(), says(FIRST), *odd)] + ["[" * 100_000 + "\n"]
             + [json.dumps(e) + "\n" for e in (says(SECOND), DONE)])
    result, log = streamed(tmp_path, lines)
    assert result.model_changed == CHANGED and log.splitlines()[-2] == f"MODEL-CHANGED {CHANGED}"
    assert "(an event the log cannot show: AttributeError)" in log and "\n5\n" in log


def test_a_session_whose_events_were_not_read_to_their_end_counts_as_changed(tmp_path):
    def broken():
        yield json.dumps(init()) + "\n"
        yield json.dumps(says(FIRST)) + "\n"
        raise OSError("the pipe is gone")
    (tmp_path / "claude").mkdir()
    result, log = streamed(tmp_path / "claude", broken())
    assert result.model_changed == f"{FIRST} -> ? (events not read: OSError)"
    assert log.splitlines()[-2] == f"MODEL-CHANGED {result.model_changed}"
    assert agents.last_run_change(tmp_path / "claude") == result.model_changed
    (tmp_path / "codex").mkdir()
    result, log = streamed(tmp_path / "codex", broken(), agent="codex")     # a Codex run has no models to lose
    assert result.model_changed == "" and "MODEL-CHANGED" not in log


def test_a_cut_off_log_with_no_line_end_in_what_is_read_of_it_is_read_from_its_events(tmp_path):
    cut_off(tmp_path, [init(), says(FIRST), says(SECOND)])
    (tmp_path / "run-1.out").write_text(f"START 2026-01-01T00:00:00Z claude {FIRST} /w\n" + "x" * 80_000)
    assert agents.last_run_change(tmp_path) == CHANGED


def test_a_usage_record_takes_any_text(tmp_path):
    usage.record(tmp_path / "w", tmp_path / "w" / "jobs" / "J", {"modelUsage": {"\ud83d": 1}})
    assert "ud83d" in (tmp_path / "w" / usage.LOG).read_text()


def test_an_error_message_the_cli_writes_itself_is_no_change(tmp_path):
    result, _log = run_events(tmp_path, [init(), says(FIRST), says("<synthetic>", VALIDATION_503)], code=1)
    assert result.models == {FIRST: 1} and result.model_changed == "" and result.momentary


def test_a_codex_run_has_no_models(tmp_path):
    result, _log = run_events(tmp_path, [*CODEX_EVENTS, notice()], agent="codex", model="m")
    assert result.models == {} and result.model_changed == ""


@pytest.mark.parametrize("category", ["rate_limit", "usage limit reached, resets at 9pm", "two\nlines", ["x"]])
def test_the_line_in_the_log_is_never_a_usage_limit(tmp_path, category):
    result, log = run_events(tmp_path, [init(), notice(category)], code=1)
    assert not result.limited and result.model_changed == f"{CHANGED} (notice: ?)" and "limit" not in log


# --- the lanes ------------------------------------------------------------------------------------

def scripted(monkeypatch, runs):
    """The agent's runs in turn, each (a function of its task, its `model_changed`); returns the tasks."""
    seen, left = [], iter(runs)

    def agent(task, launch=None):
        seen.append(task)
        writes, changed = next(left)
        writes(task)
        task.log_out.write_text("START\nEXIT 0\n")
        return agents.AgentResult(exit_code=0, seconds=1.0, model_changed=changed)
    monkeypatch.setattr(agents, "run_agent", agent)
    return seen


@needs_git
@pytest.mark.parametrize("repairs", [0, 1])
def test_a_round_whose_session_changed_model_delivers_nothing(live, monkeypatch, repairs):  # noqa: F811
    """In the main run, and in a repair after a main run that kept its model."""
    ctx, _board = live
    ctx = dataclasses.replace(ctx, gh=FakeGH(), transport=FakeTransport())
    job = new_job(f"PKG-{NAME}")
    job.number = 1
    lane = lane_for(job)
    assert lane.keeps_wip

    def writes(task):
        (task.workdir / PKG / "README.md").write_text("# QSeries\n")
        (lane_dir / "scratch" / "left.md").write_text("x")
    lane_dir = ctx.wdir / "jobs" / job.id
    seen = scripted(monkeypatch, [(writes, "")] * repairs + [(writes, f"{CHANGED} (notice: example)")])
    monkeypatch.setattr(lane, "validate", lambda job, ctx, ws: ["readme-ids-missing: id1"] if len(seen) <= repairs
                        else pytest.fail("the checks ran on a run whose model changed"))
    for step in ("push_wip", "deliver"):
        monkeypatch.setattr(lane, step, lambda *a, step=step: pytest.fail(f"{step} after a change of model"))
    result = lane.run(job, ctx)
    assert (result.status, result.detail) == ("failed", MESSAGE) and len(seen) == repairs + 1
    rows = [json.loads(line) for line in (lane_dir / "usage.jsonl").read_text().splitlines()]
    assert [r.get("model_changed", "") for r in rows] == [""] * repairs + [f"{CHANGED} (notice: example)"]
    # Nor does the next attempt get what the run wrote.
    assert gitops.changed_files(ctx.wdir / "board", "refs/remotes/origin/main") == []
    ws = lane.prepare(job, ctx)
    assert lane.earlier_attempt(ws) == "" and not (ws.job_dir / base.UNSUBMITTED).exists()
    assert not (ws.scratch / "left.md").exists()


def test_a_run_cut_off_after_a_change_of_model_is_not_continued(tmp_path, monkeypatch):
    job = new_job("REV-PKG-Foo~2")
    lane, wdir = lane_for(job), tmp_path / "w1"
    ws = base.Workspace(job_dir=wdir / "jobs" / "REV-PKG-Foo_r2", scratch=tmp_path / "s", board=tmp_path,
                        content=tmp_path, workdir=tmp_path, report=tmp_path / "r.md", branch="b", job_id=job.id)
    ws.job_dir.mkdir(parents=True)
    results = iter([dataclasses.replace(agents.classify(1, VALIDATION_503, ""), model_changed=changed)
                    for changed in ("", CHANGED)])
    monkeypatch.setattr(agents, "run_agent", lambda task: next(results))
    sleeps = []
    monkeypatch.setattr(lane, "sleep", sleeps.append)
    with pytest.raises(base.ModelChanged):
        lane.run_agent(Ctx(wdir), ws, BRIEF)
    assert len(sleeps) == 1 and next(results, None) is None          # the first was run again, the second was not
    assert len((ws.job_dir / "usage.jsonl").read_text().splitlines()) == 2


def repairing(rh, ws, commit_on_board=False):
    """What a review's repair writes: the README of its folder, its report, and a source on the board."""
    def writes(task):
        (ws.workdir / "TauCetiRoadmap" / "Foo" / "README.md").write_text("# Foo\n\nFor every odd prime p.\n")
        sh(ws.workdir, "commit", "-q", "-am", "Foo: review repairs")
        (ws.board / "packages" / "Foo" / "sources.toml").write_text(MANIFEST_BEFORE + NEW_RECORD)
        if commit_on_board:
            sh(ws.board, "commit", "-q", "-am", "a commit the brief forbids")
        (ws.job_dir / "repair-report.md").write_text(
            "## H01 (AI review PRREVIEW-Foo~2) — applied\nThe README now states the hypothesis on p.\n")
    return writes


@needs_git
def test_a_reviews_repair_on_the_model_configured_for_it_is_no_change(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    seed_board_plan_and_manifest(rh, tmp_path)
    ctx = pool_ctx(rh)
    ctx.cfg.prreview.repair_models = {ctx.model: SECOND}
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    real, writes, used = agents.run_agent, repairing(rh, ws), []

    def agent(task):
        used.append(task.model)
        writes(task)
        lines = [json.dumps(e) + "\n" for e in (init(task.model), says(task.model), DONE)]
        return real(dataclasses.replace(task, agent="claude", claude_hook=False),
                    launch=lambda *a, **k: FakeProc(lines, 0))
    monkeypatch.setattr(agents, "run_agent", agent)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and "repaired at" in result.detail, result.detail
    assert used and set(used) == {SECOND}                    # the repair ran on the model configured for it
    assert rh.head(905) != head and "sources.toml" in rh.opened[0]["body"]


@needs_git
@pytest.mark.parametrize("commit_on_board", [False, True])
def test_a_reviews_repair_that_changed_model_is_not_pushed_and_the_review_stands(
        hub, monkeypatch, tmp_path, commit_on_board):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    seed_board_plan_and_manifest(rh, tmp_path)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    seen = scripted(monkeypatch, [(repairing(rh, ws, commit_on_board), CHANGED)])
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and f"repair not pushed: {MESSAGE}" in result.detail, result.detail
    assert len(seen) == 1 and rh.head(905) == head and len(rh.comments[905]) == 1      # the review's comment alone
    [opened] = rh.opened
    assert ("Files: `packages/Foo/reports/PRREVIEW-Foo~2.json`, "
            "`packages/Foo/reports/PRREVIEW-Foo~2.md`") in opened["body"]
    assert sh(ws.board, "show", "HEAD:packages/Foo/sources.toml").strip() == MANIFEST_BEFORE.strip()


@needs_git
@pytest.mark.parametrize("changed, finished", [(True, False), (False, False), (True, True), (False, True)])
def test_a_round_cut_off_after_a_change_of_model_leaves_nothing_to_the_next(live, changed, finished):  # noqa: F811
    """The worker was stopped under the run, or after the run's last line and before the round's check:
    the round discarded nothing, so the next round asks."""
    ctx, _board = live
    job = new_job(f"PKG-{NAME}")
    lane = lane_for(job)
    ws = lane.prepare(job, ctx)
    (ws.board / PKG / "README.md").write_text("# QSeries\n")
    (ws.scratch / "left.md").write_text("x")
    (ws.job_dir / "problems.txt").write_text("readme-ids-missing: id1\n")
    cut_off(ws.job_dir, [init("m"), says("m")] + ([says(SECOND)] if changed else []), model="m", finished=finished,
            said=f"m -> {SECOND}" if changed and finished else "")
    again = lane.prepare(job, ctx)
    assert (again.job_dir / base.UNSUBMITTED / PKG / "README.md").is_file() != changed
    assert (again.scratch / "left.md").exists() != changed and again.scratch.is_dir()
    assert bool(lane.earlier_attempt(again)) != changed
    assert (again.job_dir / "run-1.out").is_file()           # the logs stay


@needs_git
def test_another_jobs_round_forgets_a_cut_off_run_of_the_job_before_it(live):  # noqa: F811
    ctx, _board = live
    first, second = new_job(f"PKG-{NAME}"), new_job(f"TARGET-{NAME}")
    ws = lane_for(first).prepare(first, ctx)
    (ws.board / PKG / "README.md").write_text("# QSeries\n")
    (ws.scratch / "left.md").write_text("x")
    cut_off(ws.job_dir, [init("m"), says("m"), says(SECOND)], model="m")
    lane_for(second).prepare(second, ctx)
    assert not (ws.job_dir / base.UNSUBMITTED).exists() and not ws.scratch.exists()


@needs_git
def test_a_jobs_own_last_run_is_asked_about_when_the_checkout_is_on_another_jobs_branch(live):  # noqa: F811
    ctx, _board = live
    first, second = new_job(f"PKG-{NAME}"), new_job(f"TARGET-{NAME}")
    lane = lane_for(first)
    ws = lane.prepare(first, ctx)
    (ws.board / PKG / "README.md").write_text("# QSeries\n")
    lane_for(second).prepare(second, ctx)                    # keeps what the first left, as after any round
    assert (ws.job_dir / base.UNSUBMITTED / PKG / "README.md").is_file()
    (ws.job_dir / "problems.txt").write_text("readme-ids-missing: id1\n")
    cut_off(ws.job_dir, [init("m"), says("m"), says(SECOND)], model="m")     # its log, read only now
    again = lane.prepare(first, ctx)
    assert not (again.job_dir / base.UNSUBMITTED).exists() and lane.earlier_attempt(again) == ""
    assert again.scratch.is_dir()


def after_a_run(tmp_path, monkeypatch, changed, fault, where="record"):
    """A review lane and its workspace, for a run after which the bookkeeping (`where`) raises `fault`."""
    job = new_job("REV-PKG-Foo~2")
    lane, wdir = lane_for(job), tmp_path / "w1"
    ws = base.Workspace(job_dir=wdir / "jobs" / "REV-PKG-Foo_r2", scratch=tmp_path / "s", board=tmp_path,
                        content=tmp_path, workdir=tmp_path, report=tmp_path / "r.md", branch="b", job_id=job.id)
    ws.job_dir.mkdir(parents=True)
    monkeypatch.setattr(agents, "run_agent", lambda task: agents.AgentResult(exit_code=0, seconds=1.0, model_changed=changed))

    def broken(*a, **k):
        raise fault
    monkeypatch.setattr(*{"record": (usage, "record"), "restore": (base, "restore_filed")}[where], broken)
    return lane, ws, wdir


@pytest.mark.parametrize("where", ["record", "restore"])
@pytest.mark.parametrize("changed, fault, raised", [
    (CHANGED, OSError("no space left on device"), base.ModelChanged),
    ("", OSError("no space left on device"), OSError),                 # an unchanged run's fault is its own
    (CHANGED, KeyboardInterrupt(), KeyboardInterrupt),                  # a stop of the worker stays a stop:
    (CHANGED, SystemExit(143), SystemExit)])                            # the next round reads the run's log
def test_the_change_is_raised_whatever_the_bookkeeping_after_the_run_does(tmp_path, monkeypatch, changed, fault, raised,
                                                                          where):
    lane, ws, wdir = after_a_run(tmp_path, monkeypatch, changed, fault, where)
    with pytest.raises(raised):
        lane.run_once(Ctx(wdir), ws, BRIEF, "", "m")
    err = ws.job_dir / "run-1.err"                           # the fault that the change replaced is in the run's log
    assert (err.read_text() if err.exists() else "") == (
        "after the run: OSError: no space left on device\n" if raised is base.ModelChanged else "")


def test_the_change_is_raised_when_the_fault_after_the_run_cannot_be_noted(tmp_path, monkeypatch):
    lane, ws, wdir = after_a_run(tmp_path, monkeypatch, CHANGED, OSError("no space left on device"))

    def ran(task):
        task.log_err.mkdir()            # nothing can be appended to it
        return agents.AgentResult(exit_code=0, seconds=1.0, model_changed=CHANGED)
    monkeypatch.setattr(agents, "run_agent", ran)
    with pytest.raises(base.ModelChanged):
        lane.run_once(Ctx(wdir), ws, BRIEF, "", "m")


@needs_git
def test_a_port_whose_session_changed_model_leaves_no_branch_to_build_on(tmp_path):
    content, board = tmp_path / "content", tmp_path / "board"
    for repo in (content, board):
        repo.mkdir()
        sh(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text("x\n")
        sh(repo, "add", "f")
        sh(repo, "commit", "-q", "-m", "one")
    wt = pr._add_worktree(content, tmp_path / "w1" / "port" / "Foo")
    sh(wt, "checkout", "-q", "-b", "roadmap/foo")
    (wt / "g").write_text("written after the change\n")
    sh(wt, "add", "g")
    sh(wt, "commit", "-q", "-m", "the roadmap")
    job_dir = tmp_path / "w1" / "jobs" / "PORT-Foo"
    (job_dir / "scratch").mkdir(parents=True)
    ws = base.Workspace(job_dir=job_dir, scratch=job_dir / "scratch", board=board, content=content, workdir=wt,
                        report=board / "r.md", branch="b", extra={"branch": "roadmap/foo"}, job_id="PORT-Foo")
    lane_for(new_job("PORT-Foo")).discard(ws)
    assert not wt.exists() and sh(content, "branch", "--list", "roadmap/foo") == ""
    assert not ws.scratch.exists() and sh(content, "worktree", "list").count("\n") == 0
    pr._add_worktree(content, wt)                              # the next attempt's worktree, and its brief's first step
    sh(wt, "checkout", "-q", "-b", "roadmap/foo")
    assert sh(wt, "rev-parse", "HEAD") == sh(content, "rev-parse", "main")


def test_a_summary_written_by_a_session_that_changed_model_is_refused(tmp_path):
    subject = summary.Subject(kind="new", folders=["TauCetiRoadmap/Alpha"])

    def run(brief, attempt):
        (tmp_path / summary.OUT_NAME).write_text("A text that would pass.\n")
        return SimpleNamespace(limited=False, model_changed=CHANGED)
    assert summary.write_summary(tmp_path, subject, "t", [], run) == ("", ["the agent's session changed model"])


@needs_git
@pytest.mark.parametrize("changed, finished", [(True, False), (False, False), (True, True), (False, True)])
def test_a_port_does_not_start_beside_the_branch_of_a_run_cut_off_after_a_change(tmp_path, monkeypatch, changed,
                                                                                 finished):
    content, board = tmp_path / "content", tmp_path / "board"
    for repo in (content, board):
        repo.mkdir()
        sh(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text("x\n")
        sh(repo, "add", "f")
        sh(repo, "commit", "-q", "-m", "one")
    sh(content, "branch", "roadmap/foo")                       # what the run left
    job, job_dir = new_job("PORT-Foo"), tmp_path / "w1" / "jobs" / "PORT-Foo"
    cut_off(job_dir, [init("m"), says("m")] + ([says(SECOND)] if changed else []), model="m", finished=finished,
            said=f"m -> {SECOND}" if changed and finished else "")
    ws = base.Workspace(job_dir=job_dir, scratch=job_dir / "scratch", board=board, content=content, workdir=content,
                        report=board / "r.md", branch="b", job_id=job.id)
    monkeypatch.setattr(base.Lane, "prepare", lambda self, job, ctx: ws)
    for name, stand_in in (("open_roadmap_prs", lambda ctx: []), ("ensure_in_order_logged", lambda *a: []),
                           ("sibling_checkouts", lambda *a, **k: []),
                           ("fresh_worktree", lambda ctx, content, name, kind, ws=None:
                            pr._add_worktree(content, tmp_path / "w1" / kind / name))):
        monkeypatch.setattr(port, name, stand_in)
    lane = lane_for(job)
    monkeypatch.setattr(lane, "adding", lambda *a: False)
    got = lane.prepare(job, SimpleNamespace(cfg=example_config(), dry_run=False))
    assert got.extra["branch"] == "roadmap/foo" and (sh(content, "branch", "--list", "roadmap/foo") == "") == changed


def test_an_overview_written_by_a_session_that_changed_model_is_refused(tmp_path):
    plan = {"fold_guide": True, "directions": [], "headlines": [{"statement": "Lagrange", "where": "2.1"}]}
    lines = [json.dumps(e) + "\n" for e in (init(), says(FIRST), says(SECOND), DONE)]

    def launch(argv, cwd=None, **kwargs):
        agent_writing(OPENING, plan)(argv, cwd=cwd)           # the files of a proposal that would pass
        return FakeProc(lines, 0)
    got = overview.propose(context(tmp_path), tmp_path / "w", "Toy", "TauCetiRoadmap/Toy/README.md", OLD,
                           "import Mathlib\n", agent="claude", model="m", launch=launch)
    assert got.new == "" and got.why == "the agent's session changed model"
    assert not (tmp_path / "w" / "run-2.out").exists()         # and it is not asked again


def test_an_overview_read_by_a_session_that_changed_model_is_not_proposed(tmp_path):
    """The reader of the opening (`overview.unsupported`) is a second agent so that the opening is not
    accepted on its writer's word: a reading by another model than the one asked for is no reading."""
    plan = {"fold_guide": False, "directions": []}
    good = {"sentences": [{"n": 1, "asserts": True, "supported": True}, {"n": 2, "supported": True},
                          {"n": 3, "asserts": False}]}
    write, readings = agent_writing(OPENING, plan), []

    def launch(argv, cwd=None, **kwargs):
        if not cwd.name.startswith("check-"):
            write(argv, cwd=cwd)
            return FakeProc([json.dumps(e) + "\n" for e in (init(), says(FIRST), DONE)], 0)
        readings.append(cwd.name)
        (cwd / overview.CHECK_NAME).write_text(json.dumps(good), encoding="utf-8")      # a reading that would pass
        return FakeProc([json.dumps(e) + "\n" for e in (init(), says(FIRST), says(SECOND), DONE)], 0)
    got = overview.propose(context(tmp_path), tmp_path / "w", "Toy", "TauCetiRoadmap/Toy/README.md", OLD,
                           "import Mathlib\n", agent="claude", model="m", launch=launch, check=True)
    assert got.new == "" and got.why == "the session of the agent that reads the opening changed model"
    assert readings == ["check-1"] and not (tmp_path / "w" / "run-2.out").exists()    # and it is not asked again
    assert not (tmp_path / "w" / "README.proposed.md").exists()


def test_a_stale_folder_whose_last_run_changed_model_is_emptied_down_to_a_note(tmp_path):
    """The note says, in the logs' place, what tells the job's next round to keep nothing of the run."""
    ctx = SimpleNamespace(cfg=example_config(), wdir=tmp_path / "workers" / "w1", dry_run=False)
    jobs, lines = ctx.wdir / "jobs", []

    def age(*names):
        for name in names:
            for path in (*(jobs / name).iterdir(), jobs / name):
                touch(path, 30)
    for name, events, finished in (("PORT-Cut", [init(), says(FIRST), says(SECOND)], False),
                                   ("PORT-Kept", [init(), says(FIRST)], False),
                                   ("PORT-Done", [init(), says(FIRST), says(SECOND)], True)):
        cut_off(jobs / name, [init(), says(FIRST)], finished=True)          # an earlier run that stayed on its model
        cut_off(jobs / name, events, n=2, finished=finished, said=CHANGED if finished else "")
        (jobs / name / "scratch" / "deep").mkdir(parents=True)
        (jobs / name / "scratch" / "deep" / "f").write_text("x")
        age(name)
    assert worker.prune_job_dirs(ctx, lines.append) == ["PORT-Kept"]
    for name in ("PORT-Cut", "PORT-Done"):
        assert [path.name for path in (jobs / name).iterdir()] == [agents.CHANGE_NOTE]
        assert agents.last_run_change(jobs / name) == CHANGED
    assert [line for line in lines if "PORT-Cut, PORT-Done" in line and "note" in line]
    age("PORT-Cut", "PORT-Done")
    del lines[:]
    assert worker.prune_job_dirs(ctx, lines.append) == [] and lines == []   # the note stays, and is no news twice
    cut_off(jobs / "PORT-Cut", [init(), says(FIRST)], finished=True)        # the job ran again and stayed on its model
    age("PORT-Cut")
    assert worker.prune_job_dirs(ctx, lines.append) == ["PORT-Cut"]


def half_way(tmp_path, monkeypatch, stop_at):
    """A job folder whose last run (the second) changed model, after `keep_change_note` was stopped at the
    removal of the entry named `stop_at`."""
    job_dir = tmp_path / "PORT-Foo"
    cut_off(job_dir, [init(), says(FIRST)], finished=True)
    cut_off(job_dir, [init(), says(FIRST), says(SECOND)], n=2)
    (job_dir / "scratch").mkdir()
    (job_dir / "scratch" / "f").write_text("x")
    real = {"rmtree": shutil.rmtree, "unlink": os.unlink}

    def stopping(kind):
        def remove(path, *a, **k):
            if os.path.basename(path) == stop_at:
                raise OSError("device or resource busy")
            return real[kind](path, *a, **k)
        return remove
    with monkeypatch.context() as patched:
        patched.setattr(shutil, "rmtree", stopping("rmtree"))
        patched.setattr(os, "unlink", stopping("unlink"))
        with pytest.raises(OSError):
            agents.keep_change_note(job_dir, CHANGED)
    return job_dir


@pytest.mark.parametrize("stop_at, left", [
    ("scratch", ["run-2.jsonl", "run-2.out", "scratch"]),                    # before the note: the run's own files answer
    ("run-2.out", [agents.CHANGE_NOTE, "run-2.jsonl", "run-2.out"]),        # the log goes before its events,
    ("run-2.jsonl", [agents.CHANGE_NOTE, "run-2.jsonl"])])                  # and the note is there when the log is gone
def test_a_folder_stopped_half_way_to_its_note_still_answers_for_its_last_run(tmp_path, monkeypatch, stop_at, left):
    job_dir = half_way(tmp_path, monkeypatch, stop_at)
    assert sorted(path.name for path in job_dir.iterdir()) == left
    assert agents.last_run_change(job_dir) == CHANGED
    assert agents.keep_change_note(job_dir, CHANGED)
    assert [path.name for path in job_dir.iterdir()] == [agents.CHANGE_NOTE]
    assert agents.last_run_change(job_dir) == CHANGED and not agents.keep_change_note(job_dir, CHANGED)


@pytest.mark.parametrize("stop_at", ["scratch", "run-2.out", "run-2.jsonl"])
def test_a_run_after_a_folder_was_stopped_half_way_to_its_note_is_the_one_that_answers(tmp_path, monkeypatch, stop_at):
    """It is numbered above the log that stayed, whatever else of the folder is gone."""
    job_dir, seen = half_way(tmp_path, monkeypatch, stop_at), []
    lane = lane_for(new_job("REV-PKG-Foo~2"))
    ws = base.Workspace(job_dir=job_dir, scratch=tmp_path / "s", board=tmp_path, content=tmp_path, workdir=tmp_path,
                        report=tmp_path / "r.md", branch="b", job_id="REV-PKG-Foo~2")

    def sound(task):
        seen.append(task.log_out.name)
        cut_off(job_dir, [init(), says(FIRST)], n=int(task.log_out.name.split("-")[1].split(".")[0]), finished=True)
        return agents.AgentResult(exit_code=0, seconds=1.0)
    monkeypatch.setattr(agents, "run_agent", sound)
    monkeypatch.setattr(usage, "record", lambda *a, **k: None)
    monkeypatch.setattr(base, "restore_filed", lambda *a, **k: None)
    lane.run_once(Ctx(tmp_path / "w1"), ws, BRIEF, "", "m")
    assert seen == ["run-3.out"] and agents.last_run_change(job_dir) == ""
    lane.run_once(Ctx(tmp_path / "w1"), ws, BRIEF, "repair", "m")
    assert seen == ["run-3.out", "run-4-repair.out"] and agents.last_run_change(job_dir) == ""


def test_the_note_is_written_over_no_link_and_no_link_is_followed_out_of_the_folder(tmp_path):
    job_dir, outside = tmp_path / "PORT-Foo", tmp_path / "outside"
    cut_off(job_dir, [init(), says(FIRST), says(SECOND)])
    outside.mkdir()
    (outside / "kept").write_text("kept")
    (job_dir / (agents.CHANGE_NOTE + ".new")).symlink_to(outside / "kept")
    (job_dir / agents.CHANGE_NOTE).symlink_to(outside / "kept")
    (job_dir / "a-folder").symlink_to(outside, target_is_directory=True)
    assert agents.keep_change_note(job_dir, CHANGED)
    assert [path.name for path in job_dir.iterdir()] == [agents.CHANGE_NOTE]
    assert (outside / "kept").read_text() == "kept" and not (job_dir / agents.CHANGE_NOTE).is_symlink()
    assert agents.last_run_change(job_dir) == CHANGED


def test_the_note_is_written_after_the_room_for_it_is_made(tmp_path, monkeypatch):
    """On a full disk nothing can be written until the folder's bulk is gone."""
    job_dir, real = tmp_path / "PORT-Foo", os.open
    cut_off(job_dir, [init(), says(FIRST), says(SECOND)])
    (job_dir / "scratch").mkdir()

    def full(path, flags, *a, **k):
        if flags & os.O_CREAT and (job_dir / "scratch").exists():
            raise OSError(28, "No space left on device")
        return real(path, flags, *a, **k)
    monkeypatch.setattr(os, "open", full)
    assert agents.keep_change_note(job_dir, CHANGED)
    assert [path.name for path in job_dir.iterdir()] == [agents.CHANGE_NOTE] and agents.last_run_change(job_dir) == CHANGED
