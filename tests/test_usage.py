"""Token usage per agent run: read from the CLIs' streamed events (the shapes below are the CLIs' own,
recorded on 2026-10-21 from `claude -p --output-format stream-json --verbose` 2.1.280 and `codex exec
--json` 0.155.1), rendered readably into the run log, recorded per run, and summed by `usage`."""

import json
import sys
import textwrap

from tauceti_roadmap_worker import agents, cli, usage
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import lane_for

CLAUDE_EVENTS = [
    {"type": "system", "subtype": "init", "cwd": "/w", "session_id": "s", "tools": [], "model": "m"},
    {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": ""}]}},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                   "input": {"command": "echo hello-probe"}}]}},
    {"type": "rate_limit_event", "rate_limit_info": {}},
    {"type": "user", "message": {"content": [{"type": "tool_result", "content": "You've hit your usage limit (a quote)"}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "result": "ok", "total_cost_usd": 0.021205,
     "usage": {"input_tokens": 9, "cache_creation_input_tokens": 8209, "cache_read_input_tokens": 13696,
               "output_tokens": 41, "output_tokens_details": {"thinking_tokens": 35}},
     "modelUsage": {"claude-haiku-4-5-20251001": {"inputTokens": 18, "outputTokens": 90, "cacheReadInputTokens": 27392,
                                                  "cacheCreationInputTokens": 8209, "thinkingTokens": 70,
                                                  "costUSD": 0.021205}}},
]
CODEX_EVENTS = [
    {"type": "thread.started", "thread_id": "t"},
    {"type": "turn.started"},
    {"type": "item.started", "item": {"id": "item_0", "type": "command_execution",
                                      "command": "/bin/bash -lc 'echo hello-probe'", "aggregated_output": "",
                                      "exit_code": None, "status": "in_progress"}},
    {"type": "item.completed", "item": {"id": "item_0", "type": "command_execution",
                                        "command": "/bin/bash -lc 'echo hello-probe'",
                                        "aggregated_output": "You've hit your usage limit (a quote)\n", "exit_code": 0,
                                        "status": "completed"}},
    {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "ok"}},
    {"type": "turn.completed", "usage": {"input_tokens": 27527, "cached_input_tokens": 13568,
                                         "cache_write_input_tokens": 0, "output_tokens": 41,
                                         "reasoning_output_tokens": 7}},
]


def rendered(agent, events):
    return [line for e in events for line in agents.render_event(agent, e)]


def test_the_log_shows_messages_and_tool_calls_never_tool_output():
    assert rendered("claude", CLAUDE_EVENTS) == ["→ Bash: echo hello-probe", "ok"]
    assert rendered("codex", CODEX_EVENTS) == ["$ /bin/bash -lc 'echo hello-probe'", "ok"]
    # an error the CLI reports is shown: that is where a usage-limit message arrives
    assert agents.render_event("claude", {"type": "result", "is_error": True, "result": "You're out of usage credits."}) \
        == ["You're out of usage credits."]
    assert agents.render_event("codex", {"type": "turn.failed", "error": {"message": "usage limit reached"}}) \
        == ["usage limit reached"]
    assert agents.render_event("codex", {"type": "error", "message": "model is at capacity"}) == ["model is at capacity"]


def test_usage_in_one_shape_for_both_clis():
    claude = agents.usage_from_events("claude", CLAUDE_EVENTS)
    assert claude["input_tokens"] == 18 and claude["cache_read_tokens"] == 27392 and claude["cache_write_tokens"] == 8209
    assert claude["output_tokens"] == 90 and claude["thinking_tokens"] == 70          # modelUsage: every model, summed
    assert claude["cost_usd"] == 0.021205 and claude["turns"] == 2
    without_models = [*CLAUDE_EVENTS[:-1], {k: v for k, v in CLAUDE_EVENTS[-1].items() if k != "modelUsage"}]
    assert agents.usage_from_events("claude", without_models)["output_tokens"] == 41
    codex = agents.usage_from_events("codex", CODEX_EVENTS + CODEX_EVENTS[-1:])       # two turns: summed
    assert codex["input_tokens"] == 2 * (27527 - 13568) and codex["cache_read_tokens"] == 2 * 13568
    assert codex["output_tokens"] == 82 and codex["thinking_tokens"] == 14 and "cost_usd" not in codex
    assert agents.usage_from_events("claude", CLAUDE_EVENTS[:-1]) == {} == agents.usage_from_events("codex", [])


def test_a_real_process_streams_into_the_log(tmp_path, monkeypatch):
    script = tmp_path / "fake_cli.py"
    script.write_text(textwrap.dedent(f"""
        import json, sys
        brief = sys.stdin.read()
        for event in {CODEX_EVENTS!r}:
            print(json.dumps(event), flush=True)
        print("a line that is not JSON")
        print("brief chars:", len(brief), file=sys.stderr)
    """))
    task = agents.AgentRun(agent="codex", model="m", workdir=tmp_path, brief="x" * 200_000,
                           log_out=tmp_path / "run-1.out", log_err=tmp_path / "run-1.err")
    monkeypatch.setattr(agents, "command_for", lambda run: ([sys.executable, str(script)], {}, tmp_path))
    result = agents.run_agent(task, launch=__import__("subprocess").Popen)
    log = task.log_out.read_text()
    assert result.exit_code == 0 and not result.limited       # the quoted limit in a command's output is not the CLI's
    assert "$ /bin/bash -lc 'echo hello-probe'\nok\na line that is not JSON\nUSAGE {" in log and "EXIT 0 " in log
    assert result.usage["input_tokens"] == 27527 - 13568 and result.usage["thinking_tokens"] == 7
    assert len(task.log_out.with_suffix(".jsonl").read_text().splitlines()) == len(CODEX_EVENTS) + 1
    assert "brief chars: 200000" in task.log_err.read_text()   # a large brief reaches stdin whole


def test_only_the_events_that_report_usage_are_kept_in_memory(tmp_path):
    """The reader writes every line to the raw file and the log and keeps the usage events only: a
    run's other events are its whole transcript (2026-11-16: 0.8 GB held by each working worker)."""
    import io
    transcript = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 5000}]}}] * 50
    for agent, events in (("claude", CLAUDE_EVENTS), ("codex", CODEX_EVENTS)):
        stream = io.StringIO("".join(json.dumps(e) + "\n" for e in [*transcript, *events]) + "not JSON\n")
        out, raw, kept = io.StringIO(), io.StringIO(), []
        agents._read_events(stream, agent, out, raw, kept)
        assert kept and {e["type"] for e in kept} <= set(agents.USAGE_EVENTS)
        assert agents.usage_from_events(agent, kept) == agents.usage_from_events(agent, events)
        assert len(raw.getvalue().splitlines()) == len(transcript) + len(events) + 1
        assert "not JSON" in out.getvalue()


def test_releasing_memory_never_fails(monkeypatch):
    from tauceti_roadmap_worker import worker
    assert worker.release_memory is agents.release_memory       # the loop trims after each round with the same call
    agents.release_memory()
    monkeypatch.setattr(agents.ctypes, "CDLL", lambda name: (_ for _ in ()).throw(OSError("no such library")))
    agents.release_memory()


def test_memory_is_released_before_the_agent_is_launched(tmp_path, monkeypatch):
    """What preparing the brief needed is given back before the worker waits on its agent (2026-11-16:
    0.76 GB carried through every job by each worker)."""
    order = []
    monkeypatch.setattr(agents, "release_memory", lambda: order.append("released"))
    monkeypatch.setattr(agents, "command_for", lambda run: ([sys.executable, "-c", "pass"], {}, tmp_path))
    real = __import__("subprocess").Popen

    def launch(*a, **k):
        order.append("launched")
        return real(*a, **k)
    task = agents.AgentRun(agent="codex", model="m", workdir=tmp_path, brief="b",
                           log_out=tmp_path / "run-1.out", log_err=tmp_path / "run-1.err")
    assert agents.run_agent(task, launch=launch).exit_code == 0
    assert order == ["released", "launched"]


def test_command_lines_ask_for_the_event_streams(tmp_path):
    run = agents.AgentRun(agent="claude", model="m", workdir=tmp_path, brief="b", log_out=tmp_path / "o",
                          log_err=tmp_path / "e", claude_hook=False)
    argv, _env, _cwd = agents.command_for(run, {"HOME": "/h", "PATH": "/bin"})
    assert argv[argv.index("--output-format") + 1] == "stream-json" and "--verbose" in argv
    argv, _env, _cwd = agents.command_for(agents.AgentRun(**{**run.__dict__, "agent": "codex"}), {"HOME": "/h"})
    assert "--json" in argv and argv[-1] == "-"


def test_every_run_of_a_lane_is_recorded(tmp_path, monkeypatch):
    from tauceti_roadmap_worker.lanes import base
    job = new_job("REV-PKG-Foo~2")
    lane = lane_for(job)
    ws = base.Workspace(job_dir=tmp_path / "w1" / "jobs" / "REV-PKG-Foo_r2", scratch=tmp_path / "s", board=tmp_path,
                        content=tmp_path, workdir=tmp_path, report=tmp_path / "r.md", branch="b", job_id=job.id)
    ws.job_dir.mkdir(parents=True)

    class Ctx:
        agent, model, worker_id, wdir = "claude", "fable", "w1", tmp_path / "w1"
        cfg = type("C", (), {"agents": type("A", (), {"timeout_minutes": 1})(),
                             "sandbox": type("S", (), {"profile": "off", "proxy_url": "", "netjail": "",
                                                       "claude_hook": False})()})()
    monkeypatch.setattr(agents, "run_agent", lambda task: agents.AgentResult(
        exit_code=0, seconds=12.5, usage={"input_tokens": 5, "output_tokens": 7, "cost_usd": 0.5}))
    lane.run_agent(Ctx(), ws, "the brief", "repair")
    lane.run_agent(Ctx(), ws, "the brief")
    rows = [json.loads(line) for line in (tmp_path / "w1" / "usage.jsonl").read_text().splitlines()]
    assert [r["run"] for r in rows] == ["run-1-repair", "run-1"]          # no .out written by the fake: same count
    assert rows[0]["job"] == "REV-PKG-Foo~2" and rows[0]["kind"] == "review" and rows[0]["label"] == "repair"
    assert rows[1]["label"] == "main" and rows[1]["output_tokens"] == 7 and rows[1]["brief_chars"] == len("the brief")
    assert (ws.job_dir / "usage.jsonl").read_text() == (tmp_path / "w1" / "usage.jsonl").read_text()
    # One brief on another model of the same agent (a review's repair): the agent is launched with it and the record names it.
    seen = []
    monkeypatch.setattr(agents, "run_agent", lambda task: seen.append(task.model) or agents.AgentResult(exit_code=0, seconds=1))
    lane.run_agent(Ctx(), ws, "the brief", "repair", model="claude-opus-5-5")
    last = json.loads((tmp_path / "w1" / "usage.jsonl").read_text().splitlines()[-1])
    assert seen == ["claude-opus-5-5"] and last["model"] == "claude-opus-5-5" and rows[0]["model"] == "fable"


def test_summary_by_lane_and_the_command(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    rows = [{"at": "2026-10-20T10:00:00Z", "lane": "ReviewLane", "kind": "review", "seconds": 3600,
             "input_tokens": 1000, "cache_read_tokens": 2_000_000, "output_tokens": 50_000, "cost_usd": 1.5},
            {"at": "2026-10-21T10:00:00Z", "lane": "ReviewLane", "kind": "review", "seconds": 1800,
             "output_tokens": 25_000},
            {"at": "2026-10-21T11:00:00Z", "lane": "FixLane", "kind": "fix", "seconds": 60}]
    for name, recs in (("w1", rows[:2]), ("w2", rows[2:])):
        (state / "workers" / name).mkdir(parents=True)
        (state / "workers" / name / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs) + "junk\n")
    summary = usage.summarize(usage.load(state))
    assert [r["lane"] for r in summary] == ["ReviewLane", "FixLane"]
    assert summary[0]["runs"] == 2 and summary[0]["output_tokens"] == 75_000 and summary[0]["cost_usd"] == 1.5
    assert summary[1]["reported"] == 0                                    # a run whose CLI reported nothing
    assert usage.summarize(usage.load(state), by="day", since="2026-10-21")[0]["day"] == "2026-10-21"
    assert len(usage.load(state, "w2")) == 1
    table = usage.table(summary, "lane")
    assert "ReviewLane" in table and "0.075M" in table and "2.000M" in table and "1.50" in table
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(state))
    from pathlib import Path
    conf = Path(__file__).resolve().parents[1] / "tauceti-roadmap.toml.example"
    assert cli.main(["--conf", str(conf), "usage", "--by", "kind"]) == 0
    assert "review" in capsys.readouterr().out


def test_a_timeout_kills_the_agent_and_what_it_started(tmp_path, monkeypatch):
    import time
    script = tmp_path / "slow_cli.py"
    # The agent starts a child that inherits its stdout and outlives it, then sleeps past the timeout.
    script.write_text(textwrap.dedent("""
        import subprocess, sys, time
        sys.stdin.read()
        print('{"type": "item.completed", "item": {"type": "agent_message", "text": "working"}}', flush=True)
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        time.sleep(300)
    """))
    task = agents.AgentRun(agent="codex", model="m", workdir=tmp_path, brief="b", timeout=2,
                           log_out=tmp_path / "run-1.out", log_err=tmp_path / "run-1.err")
    monkeypatch.setattr(agents, "command_for", lambda run: ([sys.executable, str(script)], {}, tmp_path))
    started = time.monotonic()
    result = agents.run_agent(task, launch=__import__("subprocess").Popen)
    assert result.timed_out and result.exit_code == 124
    assert time.monotonic() - started < 30                      # the grandchild did not hold the pipe open
    assert "working" in task.log_out.read_text() and "wall-clock timeout" in task.log_out.read_text()


def _gone(pid: int) -> bool:
    """Whether the process has ended (reaped, or waiting to be)."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
            return fh.read().rpartition(")")[2].split()[0] == "Z"
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return True


def _until(condition, seconds: float = 30.0) -> bool:
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


def _child(task) -> int:
    """The process id a test agent wrote as its first event; 0 when it wrote none."""
    try:
        first = task.log_out.with_suffix(".jsonl").read_text().splitlines()[:1]
        return int(json.loads(first[0])["child"]) if first else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def _kill(pid: int) -> None:
    import os
    import signal
    if pid > 0:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _readers(before) -> list:
    """The threads that read an agent's events and were started after `before` was taken."""
    import threading
    return [t for t in threading.enumerate() if t.name == agents.READER_NAME and t not in before]


def test_an_agent_whose_events_can_no_longer_be_read_is_stopped(tmp_path, monkeypatch):
    """A reader that failed leaves an agent nobody reads: it would fill the pipe and wait out the run's
    timeout. It is stopped at once, with the processes it started, and the run's log says why."""
    import signal
    import time
    script = tmp_path / "busy_cli.py"
    script.write_text(textwrap.dedent("""
        import json, subprocess, sys, time
        sys.stdin.read()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        print(json.dumps({"type": "note", "child": child.pid}), flush=True)
        time.sleep(300)
    """))

    def failing(stream, agent, out, raw, events, session=None, reading=None):
        raw.write(stream.readline())
        raw.flush()
        raise OSError("no space left for the log")
    monkeypatch.setattr(agents, "_read_events", failing)
    monkeypatch.setattr(agents, "command_for", lambda run: ([sys.executable, str(script)], {}, tmp_path))
    for agent, changed in (("claude", "m -> ? (events not read: OSError)"), ("codex", "")):
        folder = tmp_path / agent
        folder.mkdir()
        task = agents.AgentRun(agent=agent, model="m", workdir=tmp_path, brief="b", timeout=240, claude_hook=False,
                               log_out=folder / "run-1.out", log_err=folder / "run-1.err")
        try:
            started = time.monotonic()
            result = agents.run_agent(task, launch=__import__("subprocess").Popen)
            assert time.monotonic() - started < 120             # not the timeout, nor the agent's own five minutes
            assert result.exit_code == -signal.SIGKILL and not result.timed_out and result.model_changed == changed
            lines = task.log_out.read_text().splitlines()
            assert "the agent's events were not read to their end (OSError)" in lines and lines[-1].startswith("EXIT -9 ")
            assert agents.STILL_OPEN not in lines               # the reader had ended: nothing was still being read
            child = _child(task)
            assert child and _until(lambda: _gone(child))       # what the agent started went with it
        finally:
            _kill(_child(task))


def test_a_process_the_agent_left_behind_does_not_hold_the_run(tmp_path, monkeypatch):
    """A process that outlives the agent and kept its stdout holds the pipe open: the reader is still
    inside a read when the agent has ended, and closing the stream from the waiting thread would wait
    for that process. The run ends with what the agent wrote; the reader closes the stream when the
    pipe does end."""
    import subprocess
    import threading
    import time
    script = tmp_path / "leaving_cli.py"
    script.write_text(textwrap.dedent(f"""
        import json, subprocess, sys
        sys.stdin.read()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        print(json.dumps({{"type": "note", "child": child.pid}}), flush=True)
        for event in {CODEX_EVENTS!r}:
            print(json.dumps(event), flush=True)
    """))
    started_procs = []

    def launch(*args, **kwargs):
        started_procs.append(subprocess.Popen(*args, **kwargs))
        return started_procs[-1]
    monkeypatch.setattr(agents, "READER_WAIT", 5)
    monkeypatch.setattr(agents, "command_for", lambda run: ([sys.executable, str(script)], {}, tmp_path))
    task = agents.AgentRun(agent="codex", model="m", workdir=tmp_path, brief="b", timeout=240,
                           log_out=tmp_path / "run-1.out", log_err=tmp_path / "run-1.err")
    started = time.monotonic()
    before, readers = set(threading.enumerate()), []
    try:
        result = agents.run_agent(task, launch=launch)
        elapsed = time.monotonic() - started
        child = _child(task)
        readers = _readers(before)
        assert elapsed < 120 and child and not _gone(child)     # the run did not wait for the process left behind
        assert len(readers) == 1 and readers[0].is_alive()      # which still holds the pipe
        assert result.exit_code == 0 and result.usage["input_tokens"] == 27527 - 13568
        lines = task.log_out.read_text().splitlines()
        assert lines[-1].startswith("EXIT 0 ") and lines[-2].startswith("USAGE {")
        assert agents.STILL_OPEN in lines                       # and its log says that it did not see the end
        assert not any("not read to their end" in line for line in lines)
    finally:
        _kill(_child(task))
    for reader in readers:
        reader.join(timeout=30)
        assert not reader.is_alive()                            # the pipe ended: the reader is done
    assert started_procs[0].stdout.closed                       # and it closed the stream


def test_what_a_process_left_behind_writes_after_the_run_is_no_part_of_it(tmp_path, monkeypatch):
    """A process the agent left behind can write into the agent's stdout for as long as it lives, and so
    while the run writes its closing lines. From then on the reader takes no line: the run ends as it
    would have, its log ends with its own last line and says of the session what the run's result says,
    and the reading ends at the next line."""
    import subprocess
    import threading
    script, wrote = tmp_path / "talkative_cli.py", tmp_path / "wrote"
    chatter = textwrap.dedent(f"""
        import json, sys, time
        try:
            for n in range(60000):
                said = {{"type": "assistant", "message": {{"model": f"claude-other-{{n}}", "content": []}}}}
                print(json.dumps(said), flush=True)
                if not n:
                    open({str(wrote)!r}, "w").close()
                time.sleep(0.001)
        except BrokenPipeError:
            pass
    """)
    script.write_text(textwrap.dedent(f"""
        import json, os, subprocess, sys, time
        sys.stdin.read()
        print(json.dumps({{"type": "note", "child": 0}}), flush=True)
        for event in {CLAUDE_EVENTS!r}:
            print(json.dumps(event), flush=True)
        child = subprocess.Popen([sys.executable, "-c", {chatter!r}], stderr=subprocess.DEVNULL)
        print(json.dumps({{"type": "note", "child": child.pid}}), flush=True)
        end = time.monotonic() + 120                # it ends when the process it leaves has written, not before
        while not os.path.exists({str(wrote)!r}) and time.monotonic() < end:
            time.sleep(0.01)
    """))
    started_procs = []

    def launch(*args, **kwargs):
        started_procs.append(subprocess.Popen(*args, **kwargs))
        return started_procs[-1]

    def child_of(task) -> int:
        try:
            notes = [json.loads(line) for line in task.log_out.with_suffix(".jsonl").read_text().splitlines()
                     if line.startswith('{"type": "note"')]
            return max((int(note["child"]) for note in notes), default=0)
        except (OSError, ValueError, KeyError, TypeError):
            return 0
    monkeypatch.setattr(agents, "READER_WAIT", 2)
    monkeypatch.setattr(agents, "command_for", lambda run: ([sys.executable, str(script)], {}, tmp_path))
    task = agents.AgentRun(agent="claude", model="m", workdir=tmp_path, brief="b", timeout=240, claude_hook=False,
                           log_out=tmp_path / "run-1.out", log_err=tmp_path / "run-1.err")
    before = set(threading.enumerate())
    try:
        result = agents.run_agent(task, launch=launch)          # and does not fail on what the reader still counts
        log, raw, models = task.log_out.read_text(), task.log_out.with_suffix(".jsonl").read_text(), dict(result.models)
        readers = _readers(before)
        assert result.exit_code == 0 and log.splitlines()[-1].startswith("EXIT 0 ")
        assert agents.STILL_OPEN in log.splitlines()
        assert "claude-other-0" in models and result.model_changed          # what came before the end is the run's
        assert agents.last_run_change(tmp_path) == result.model_changed
        assert all(_until(lambda: not reader.is_alive(), 60) for reader in readers)
        assert started_procs[0].stdout.closed
        assert task.log_out.read_text() == log and task.log_out.with_suffix(".jsonl").read_text() == raw
        assert result.models == models
    finally:
        _kill(child_of(task))


def test_the_line_the_reader_is_inside_when_the_run_ends_is_waited_for(tmp_path, monkeypatch):
    """The run's wait for the reader can end while the reader is inside one line. The run waits for that
    line and for no other: the line stands before the run's closing lines, an error in taking it is the
    run's to report, and no later line is taken, not one that arrives before the closing lines are
    written either. No step here is timed: the reader stays inside the line until the run has come for
    the lock, and the run writes its closing lines when the reader has dealt with the lines that follow."""
    import io
    import threading
    import time
    take, plain = agents._read_line, agents.Reading
    monkeypatch.setattr(agents, "READER_WAIT", 0.2)

    def says(text, model="m", **more):
        said = {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]}}
        return json.dumps({**said, **more}) + "\n"

    def one(folder, fails: bool) -> None:
        inside, came, taken, failed, later, dealt = (threading.Event() for _ in range(6))
        waited = []

        def reads() -> bool:
            return threading.current_thread().name == agents.READER_NAME

        class Watched:
            """The reading's lock, with what the test needs to know of it."""

            def __init__(self):
                self.lock = threading.Lock()

            def __enter__(self):
                if not reads():
                    came.set()                  # the run's wait for the reader is over
                elif failed.is_set():
                    time.sleep(0.3)             # the reader whose line failed comes back after the run
                self.lock.acquire()
                if not reads():
                    waited.append(taken.is_set())

            def __exit__(self, *error):
                self.lock.release()
                if not reads():                 # the reading is shut: the lines that follow arrive now,
                    later.set()                 # and the closing lines are written when the reader has
                    dealt.wait(120)             # dealt with them

        def held(line, agent, out, raw, events, session):
            if '"held"' not in line:
                return take(line, agent, out, raw, events, session)
            inside.set()
            came.wait(120)
            time.sleep(0.3)                     # a run that does not wait for this line has the lock by now
            try:
                if fails:
                    failed.set()
                    raise OSError("no space left for the log")
                take(line, agent, out, raw, events, session)
            finally:
                taken.set()

        def lines():
            try:
                yield says("before")
                yield says("the held line", held=True)
                later.wait(120)                 # a process left behind writes on
                yield says("after the run", model="claude-late")
                yield says("never read", model="claude-later")
            finally:
                dealt.set()                     # read to the end, or closed by the reader

        class Held:
            def __init__(self):
                self.stdin, self.stdout = io.StringIO(), lines()

            def wait(self, timeout=None):       # the agent ends while the reader is inside the held line
                inside.wait(120)
                return 0

            def poll(self):
                return 0

            def kill(self):
                pass
        monkeypatch.setattr(agents, "_read_line", held)
        monkeypatch.setattr(agents, "Reading", lambda: plain(lock=Watched()))
        folder.mkdir()
        task = agents.AgentRun(agent="claude", model="m", workdir=tmp_path, brief="b", claude_hook=False,
                               log_out=folder / "run-1.out", log_err=folder / "run-1.err")
        before = set(threading.enumerate())
        try:
            result = agents.run_agent(task, launch=lambda *a, **k: Held())
            assert came.is_set() and waited == [True]   # the run had the lock when the line was done, not before
            log, raw = task.log_out.read_text(), task.log_out.with_suffix(".jsonl").read_text()
            shown = log.splitlines()
            assert result.exit_code == 0 and shown[-1].startswith("EXIT 0 ") and agents.STILL_OPEN in shown
            if fails:
                assert "the agent's events were not read to their end (OSError)" in shown
                assert "events not read: OSError" in result.model_changed
                assert "the held line" not in log
            else:
                assert shown.index("the held line") < shown.index(agents.STILL_OPEN) and not result.model_changed
                assert not any("not read to their end" in line for line in shown)
            assert dealt.is_set()
            assert all(_until(lambda: not reader.is_alive(), 60) for reader in _readers(before))
            assert task.log_out.read_text() == log and task.log_out.with_suffix(".jsonl").read_text() == raw
            assert "claude-late" not in result.models and "after the run" not in log
        finally:
            for event in (came, later, dealt):
                event.set()
    one(tmp_path / "held", False)
    one(tmp_path / "failing", True)


def test_an_agent_that_has_ended_is_sent_nothing(tmp_path):
    """The reader can fail after the agent has ended (the run then has its result). The processes the agent
    left behind are still in its process group, and they are not the reader's to stop; an agent that is
    still running is stopped with its group."""
    import signal
    import subprocess
    import time
    note = tmp_path / "child.pid"
    ended = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import subprocess, sys
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        open({str(note)!r}, "w").write(str(child.pid))
    """)], start_new_session=True)
    running = None
    try:
        assert ended.wait(timeout=60) == 0
        child = int(note.read_text())
        agents._stop_group(ended)
        time.sleep(0.5)
        assert not _gone(child)
        running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"], start_new_session=True)
        agents._stop_group(running)
        assert running.wait(timeout=60) == -signal.SIGKILL
    finally:
        for proc in (ended, running):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=60)
        try:
            _kill(int(note.read_text()))
        except (OSError, ValueError):
            pass


def test_a_usage_event_of_an_unread_shape_leaves_the_usage_unknown(tmp_path):
    """The usage is read after the agent has ended and before the run's closing lines are written: an
    event that carries it in another shape must not end the round there."""
    from .test_usage_limit_messages import FakeProc
    odd_claude = ({"type": "result", "modelUsage": {"m": {"inputTokens": "many"}}},
                  {"type": "result", "usage": [1, 2]},
                  {"type": "result", "usage": {"output_tokens": 3, "output_tokens_details": "none"}},
                  {"type": "result", "usage": {}, "total_cost_usd": "free"},
                  {"type": "result", "usage": {}, "num_turns": [2]},
                  {"type": "result", "usage": {"input_tokens": float("inf")}},
                  {"type": "result", "usage": {"input_tokens": -5}},
                  {"type": "result", "usage": {}, "total_cost_usd": float("nan")},
                  {"type": "result", "usage": {}, "total_cost_usd": float("inf")},
                  {"type": "result", "usage": {}, "total_cost_usd": -1})
    for event in odd_claude:
        assert agents.usage_from_events("claude", [*CLAUDE_EVENTS[:-1], event]) == {}
    for usage_field in ([1], "none", {"input_tokens": "many"}, {"input_tokens": 1, "cached_input_tokens": [3]}):
        assert agents.usage_from_events("codex", [{"type": "turn.completed", "usage": usage_field}]) == {}
    assert agents.usage_from_events("claude", CLAUDE_EVENTS)["turns"] == 2      # the read shapes as before
    task = agents.AgentRun(agent="claude", model="m", workdir=tmp_path, brief="b", claude_hook=False,
                           log_out=tmp_path / "run-1.out", log_err=tmp_path / "run-1.err")
    lines = [json.dumps(e) + "\n" for e in (*CLAUDE_EVENTS[:-1], odd_claude[0])]
    result = agents.run_agent(task, launch=lambda *a, **k: FakeProc(lines, 0))
    log = task.log_out.read_text().splitlines()
    assert result.usage == {} and result.exit_code == 0
    assert log[-1].startswith("EXIT 0 ") and not any(line.startswith("USAGE ") for line in log)
    assert log[-2] == "the agent's usage was not read (ValueError)"      # unknown, and the log says why
    assert agents.STILL_OPEN not in log                                    # the output was read to its end
    again = agents.classify(1, "\n".join(log), "")                        # which reads as no limit and no passing error
    assert not again.limited and not again.transient and result.ok
