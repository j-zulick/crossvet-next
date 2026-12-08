"""Live checks with a real Herdr core (``hc``). No model is called and nothing is spent.

They run only with ``CROSSVET_LIVE=1`` and ``hc`` on PATH:

    CROSSVET_LIVE=1 uv run pytest tests/live/test_herdr_live.py -q -rs

Each test uses its own Herdr session (``HC_SESSION``) and scratch state and config folders, so your
own terminals and settings are not touched; the session's core is stopped afterwards. The scratch folders
live under a short path in /tmp because macOS allows only 103 bytes for Herdr's socket path, and pytest's
own temporary folders are too long for that.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import pytest

from crossvet import handoff, status
from crossvet.lab import Lab

HC = shutil.which("hc")
pytestmark = pytest.mark.skipif(os.environ.get("CROSSVET_LIVE") != "1" or not HC,
                                reason="needs CROSSVET_LIVE=1 and Herdr's hc on PATH")


@pytest.fixture
def session(tmp_path, monkeypatch):
    """A scratch Herdr session; a stand-in claude on PATH that prints its task and exits."""
    short = tempfile.mkdtemp(prefix="cvhc", dir="/tmp")  # short on purpose: Herdr's socket lives under it
    monkeypatch.setenv("HC_SESSION", f"cv{os.getpid() % 100000}")
    monkeypatch.setenv("XDG_STATE_HOME", os.path.join(short, "s"))
    monkeypatch.setenv("XDG_CONFIG_HOME", os.path.join(short, "c"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text(f"#!{sys.executable}\nimport sys\nprint('reviewed: ' + sys.argv[2])\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    yield tmp_path
    subprocess.run([HC, "server", "stop"], capture_output=True, timeout=30, check=False)
    shutil.rmtree(short, ignore_errors=True)


def test_a_handoff_in_a_real_herdr_terminal_returns_its_output_without_a_shell(session):
    lab = Lab(str(session / "lab.db"))
    task = "Check the cap; $(echo SHELL-RAN) --bg"
    hid = handoff.submit(lab, "claude-code", task, str(session), timeout=60, wait=True, runner="herdr")
    text = handoff.describe(Lab(str(session / "lab.db")), hid, with_result=True)  # a new Lab: as after a restart
    assert "done" in text, text
    assert "reviewed: Check the cap; $(echo SHELL-RAN) --bg" in text.replace("\n", ""), text
    assert handoff.terminal(lab, hid)["address"]


def test_herdr_shows_crossvets_blocked_report(session):
    code = "import time; from crossvet import status; status.report('blocked', message='a spend cap stopped the call'); time.sleep(60)"
    run = subprocess.run([HC, "run", "--bg", "--json", "--no-parent", "--name", "crossvet-status", "--", sys.executable, "-c", code],
                         capture_output=True, text=True, timeout=30, check=False)
    address = json.loads(run.stdout)["address"]
    seen = ""
    for _ in range(20):
        got = json.loads(subprocess.run([HC, "get", "--json", address], capture_output=True, text=True, timeout=30, check=False).stdout)
        seen = (got.get("status") or {}).get("state") or ""
        if seen:
            break
        time.sleep(0.5)
    subprocess.run([HC, "kill", "--json", address], capture_output=True, timeout=30, check=False)
    assert seen == "blocked" and status.sequence("blocked").startswith("\x1b]7501;state=blocked")
