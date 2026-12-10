"""Handoffs in a Herdr terminal: a stand-in ``hc`` records what Crossvet asks it and plays Herdr's JSON replies."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from crossvet import cli, handoff
from crossvet.config import parse

HC = r'''#!{python}
"""A stand-in for Herdr's hc: run starts the program at once and keeps its output; get, read and kill answer in JSON."""
import json, pathlib, subprocess, sys
state_file = pathlib.Path(__file__).with_name("hc-state.json")
state = json.loads(state_file.read_text()) if state_file.exists() else {{"calls": [], "terminals": {{}}}}
args = sys.argv[1:]
state["calls"].append(args)
def save(): state_file.write_text(json.dumps(state))
mode = pathlib.Path(__file__).with_name("hc-mode").read_text().strip() if pathlib.Path(__file__).with_name("hc-mode").exists() else "finish"
if args[0] == "run":
    argv = args[args.index("--") + 1:]
    cwd = args[args.index("--cwd") + 1]
    address = "t" + str(len(state["terminals"]) + 1)
    if mode == "refuse":
        save(); sys.stderr.write("name_taken: crossvet-1 is live\n"); sys.exit(4)
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)  # no shell: argv as given
    live = mode in ("live", "blocked")
    state["terminals"][address] = {{"address": address, "state": "live" if live else "finished", "exit_code": None if live else done.returncode,
                                   "created_ms": 1000, "finished_ms": None if live else 5000, "text": done.stdout,
                                   "status": {{"state": "blocked"}} if mode == "blocked" else {{"state": "working"}} if live else None}}
    save(); print(json.dumps({{"address": address, "state": "live"}}))
elif args[0] in ("get", "read", "kill"):
    t = state["terminals"].get(args[-1])
    if t is None:
        save(); sys.stderr.write("not_found: no terminal " + args[-1] + "\n"); sys.exit(3)
    if args[0] == "kill":
        t.update(state="finished", exit_code=None, finished_ms=9000)
    save(); print(json.dumps({{"text": t["text"], "complete": True}} if args[0] == "read" else {{k: v for k, v in t.items() if k != "text"}}))
elif args[0] == "--version":
    print("hc 0.1.23")
'''


@pytest.fixture
def herdr(tmp_path, monkeypatch):
    """A folder on PATH with the stand-in hc and a claude that prints its task; returns the folder."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("hc", HC.format(python=sys.executable)),
                       ("claude", f"#!{sys.executable}\nimport sys\nprint('reviewed: ' + sys.argv[2])\nsys.exit(0)\n")):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    return bin_dir


def calls(bin_dir) -> list[list[str]]:
    return json.loads((bin_dir / "hc-state.json").read_text())["calls"]


def test_a_herdr_handoff_starts_without_a_shell_and_brings_back_the_result(cv, herdr, tmp_path):
    task = "Check the cap; $(rm -rf /) --bg 'x'"
    hid = handoff.submit(cv.lab, "claude-code", task, str(tmp_path), wait=True, runner="herdr")
    run = calls(herdr)[0]
    assert run[:4] == ["run", "--bg", "--json", "--outlive-parent"] and f"crossvet-handoff={hid}" in run
    after = run[run.index("--") + 1:]
    assert after == [str(herdr / "claude"), "-p", task, "--output-format", "text"]  # a full path, the task as one argument
    text = handoff.describe(cv.lab, hid, with_result=True)
    assert "done, 4 s" in text and f"reviewed: {task}" in text and "Herdr terminal t1" in text and "hc attach" not in text


def test_a_running_herdr_handoff_shows_its_status_and_survives_a_new_crossvet(herdr, tmp_path):
    from crossvet.lab import Lab

    (herdr / "hc-mode").write_text("blocked")
    lab = Lab(str(tmp_path / "lab.db"))
    hid = handoff.submit(lab, "claude-code", "review", str(tmp_path), runner="herdr")
    text = handoff.describe(lab, hid)
    assert "running (blocked: the agent is waiting for you)" in text and "hc attach t1" in text
    # a restarted Crossvet (a new Lab on the same file) sees it finish: the state lives in Herdr and the lab file, not in a thread
    state = json.loads((herdr / "hc-state.json").read_text())
    state["terminals"]["t1"].update(state="finished", exit_code=2, finished_ms=61000, status=None)
    (herdr / "hc-state.json").write_text(json.dumps(state))
    again = Lab(str(tmp_path / "lab.db"))
    assert "failed (exit 2), 60 s" in handoff.describe(again, hid, with_result=True)
    assert handoff.sync(again, hid) is False


def test_a_herdr_handoff_past_its_limit_is_ended_and_one_can_be_stopped(cv, herdr, tmp_path, monkeypatch):
    (herdr / "hc-mode").write_text("live")
    now = 1000.0
    monkeypatch.setattr(handoff, "time", SimpleNamespace(time=lambda: now))
    late = handoff.submit(cv.lab, "claude-code", "slow", str(tmp_path), timeout=1, runner="herdr")
    assert "running" in handoff.describe(cv.lab, late)
    assert ["kill", "--json", "t1"] not in calls(herdr)

    now += 2
    assert "timed out" in handoff.describe(cv.lab, late)
    assert calls(herdr).count(["kill", "--json", "t1"]) == 1

    hid = handoff.submit(cv.lab, "claude-code", "long", str(tmp_path), runner="herdr")
    assert "stopped" in handoff.stop(cv.lab, hid) and "reviewed: long" in handoff.describe(cv.lab, hid, with_result=True)
    assert "no handoff #99" in handoff.stop(cv.lab, 99)


def test_herdr_problems_are_reported_not_guessed(cv, herdr, tmp_path, monkeypatch):
    (herdr / "hc-mode").write_text("refuse")
    hid = handoff.submit(cv.lab, "claude-code", "x", str(tmp_path), runner="herdr")
    assert "failed" in handoff.describe(cv.lab, hid) and "name_taken" in handoff.describe(cv.lab, hid, with_result=True)
    (herdr / "hc-mode").write_text("live")
    gone = handoff.submit(cv.lab, "claude-code", "y", str(tmp_path), runner="herdr")
    (herdr / "hc-state.json").write_text(json.dumps({"calls": [], "terminals": {}}))
    assert "lost" in handoff.describe(cv.lab, gone)
    (herdr / "hc").unlink()
    with pytest.raises(ValueError, match="hc command is not installed"):
        handoff.submit(cv.lab, "claude-code", "z", str(tmp_path), runner="herdr")
    with pytest.raises(ValueError, match="unknown runner"):
        handoff.submit(cv.lab, "claude-code", "z", str(tmp_path), runner="tmux")


def test_the_builtin_runner_is_the_default_and_cannot_be_stopped(cv, herdr, tmp_path):
    hid = handoff.submit(cv.lab, "claude-code", "plain", str(tmp_path), wait=True)
    assert not (herdr / "hc-state.json").exists() and handoff.terminal(cv.lab, hid) == {}
    assert "only a Herdr handoff can be stopped" in handoff.stop(cv.lab, hid)


def test_the_handoff_settings_are_checked(herdr, tmp_path, monkeypatch, capsys):
    cfg = parse({"handoff": {"runner": "herdr", "timeout_seconds": 3600}})
    assert (cfg.handoff_runner, cfg.handoff_timeout) == ("herdr", 3600.0)
    assert (parse({}).handoff_runner, parse({}).handoff_timeout) == ("builtin", 900.0)
    with pytest.raises(ValueError, match="runner"):
        parse({"handoff": {"runner": "tmux"}})
    with pytest.raises(ValueError, match=r"unknown \[handoff\]"):
        parse({"handoff": {"shell": True}})
    settings = tmp_path / "crossvet.toml"
    settings.write_text('[handoff]\nrunner = "herdr"\n')
    monkeypatch.setenv("CROSSVET_CONFIG", str(settings))
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "chat.db"))
    assert cli.main(["handoff", "claude-code", "from the command", "--cwd", str(tmp_path)]) == 0
    assert "reviewed: from the command" in capsys.readouterr().out and calls(herdr)[0][0] == "run"
    assert cli.main(["handoff", "stop", "1"]) == 0 and "done" in capsys.readouterr().out


def test_a_failed_handoff_from_the_command_line_exits_1(tmp_path, monkeypatch, capsys):
    """A waited handoff whose agent fails must not report success to the shell (H7b)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text(f"#!{sys.executable}\nimport sys\nprint('could not finish')\nsys.exit(3)\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "chat.db"))
    settings = tmp_path / "crossvet.toml"
    settings.write_text('[handoff]\nrunner = "builtin"\n')
    monkeypatch.setenv("CROSSVET_CONFIG", str(settings))
    assert cli.main(["handoff", "claude-code", "a task that fails", "--cwd", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "failed (exit 3)" in out and "could not finish" in out
    (bin_dir / "claude").write_text(f"#!{sys.executable}\nprint('fine')\n")
    assert cli.main(["handoff", "claude-code", "a task that works", "--cwd", str(tmp_path)]) == 0


@pytest.mark.parametrize(("ending", "code"), [
    ("done", 0), ("failed", 1), ("timed out", 1), ("stopped", 1), ("lost", 1), (None, 1),
])
def test_every_way_a_waited_handoff_can_end_sets_the_exit_code(ending, code, tmp_path, monkeypatch, capsys):
    """Only a clean finish exits 0; failed, timed out, stopped, lost or still running at the wait's end exit 1 (H7b)."""
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "chat.db"))
    settings = tmp_path / "crossvet.toml"
    settings.write_text('[handoff]\nrunner = "builtin"\n')
    monkeypatch.setenv("CROSSVET_CONFIG", str(settings))

    def ends(lab, agent, task, cwd, **_):
        handoff_id = lab.add_handoff(agent, task, cwd)
        if ending is not None:  # None leaves it running, as when the wait runs out before Herdr reports
            lab.finish_handoff(handoff_id, ending, f"ended {ending}", 1.0)
        return handoff_id

    monkeypatch.setattr(handoff, "submit", ends)
    assert cli.main(["handoff", "claude-code", "a task", "--cwd", str(tmp_path)]) == code
    capsys.readouterr()
    assert cli.main(["handoff", "status", "1"]) == 0  # looking at a handoff is not a failure
    assert cli.main(["handoff", "result", "1"]) == 0
