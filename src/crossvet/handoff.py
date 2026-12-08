"""Hand a task to a coding agent on this computer (Claude Code or Codex) and collect its result.

    crossvet handoff claude-code "Add a test for the per-call cap" --cwd ~/code/app
    crossvet handoff status 3        crossvet handoff result 3        crossvet handoff stop 3

The agent runs headless with its own defaults, which never approve edits on their own: Claude Code
in print mode (``claude -p``) and Codex with ``codex exec --sandbox read-only``. So a handoff reads,
reviews and proposes; it only changes files if you set the agent up to allow that. Each handoff
runs in the background with a time limit, and its status and output are kept in the lab file.
No shell is used: the task is passed as one argument.

Two runners (``[handoff] runner``):

- ``builtin`` (the default): the agent is a child of the Crossvet process. If Crossvet stops, so does it.
- ``herdr``: the agent runs in a Herdr terminal (``hc run --bg``), so it outlives Crossvet, can be watched
  or taken over (``hc attach``), and reports ``working`` or ``blocked`` if the agent says so. Crossvet
  reads its state and output from Herdr when you ask for the status. Still no shell: ``hc`` gets the
  agent's full path and its arguments one by one, after ``--``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess  # noqa: S404 - runs the agent CLIs you installed and Herdr's hc, without a shell
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from crossvet.lab import Lab

AGENTS = {
    "claude-code": ("claude", lambda task: ["-p", task, "--output-format", "text"]),
    "codex": ("codex", lambda task: ["exec", "--sandbox", "read-only", task]),
}
TIMEOUT_SECONDS = 900
MAX_TASK = 20_000
RUNNERS = ("builtin", "herdr")
HC_SECONDS = 20       # one hc call
READ_LINES = 5000     # lines of the terminal's history kept as the result
POLL_SECONDS = 1.0    # between looks when a caller waits for a Herdr handoff


def installed() -> dict[str, str]:
    """Return the agents whose CLI is on this computer, with its path."""
    found = {}
    for agent, (binary, _) in AGENTS.items():
        path = shutil.which(binary)
        if path:
            found[agent] = path
    return found


def submit(lab: Lab, agent: str, task: str, cwd: str = ".", timeout: float = TIMEOUT_SECONDS, wait: bool = False,
           runner: str = "builtin") -> int:
    """Start a handoff; return its id. With ``wait``, return once it has finished."""
    if agent not in AGENTS:
        raise ValueError(f"unknown agent {agent!r}: use {', '.join(AGENTS)}")
    if runner not in RUNNERS:
        raise ValueError(f"unknown runner {runner!r}: use {', '.join(RUNNERS)}")
    if not task.strip() or len(task) > MAX_TASK:
        raise ValueError(f"a handoff task needs 1 to {MAX_TASK:,} characters")
    folder = Path(cwd).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder")
    binary = installed().get(agent)
    if not binary:
        raise ValueError(f"{AGENTS[agent][0]} is not installed on this computer, so {agent} can't take the task")
    command = [os.path.abspath(binary), *AGENTS[agent][1](task)]  # a full path: hc never reads it as a template name
    if runner == "herdr":
        hc = shutil.which("hc")
        if not hc:
            raise ValueError("[handoff] runner is herdr, but Herdr's hc command is not installed on this computer")
        return _submit_herdr(lab, hc, agent, task, folder, command, timeout, wait)
    handoff_id = lab.add_handoff(agent, task, str(folder))

    def work() -> None:
        start = time.monotonic()
        try:
            done = subprocess.run(command, cwd=folder, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
            status = "done" if done.returncode == 0 else f"failed (exit {done.returncode})"
            output = done.stdout + (f"\n[stderr]\n{done.stderr}" if done.returncode and done.stderr else "")
        except subprocess.TimeoutExpired:
            status, output = "timed out", f"stopped after {timeout:g} s"
        except OSError as exc:
            status, output = "failed", str(exc)
        lab.finish_handoff(handoff_id, status, output, time.monotonic() - start)

    thread = threading.Thread(target=work, daemon=not wait)
    thread.start()
    if wait:
        thread.join()
    return handoff_id


# --- the Herdr runner ---

def _hc(hc: str, *args: str) -> tuple[int, dict[str, Any], str]:
    """Run one hc command with JSON output; return (exit code, parsed output, error text)."""
    try:
        done = subprocess.run([hc, *args], capture_output=True, text=True, timeout=HC_SECONDS, check=False)  # noqa: S603
    except subprocess.TimeoutExpired:
        return 124, {}, f"hc {args[0]} did not answer in {HC_SECONDS} s"
    except OSError as exc:
        return 127, {}, str(exc)
    try:
        data = json.loads(done.stdout) if done.stdout.strip() else {}
    except ValueError:
        data = {}
    return done.returncode, data if isinstance(data, dict) else {}, (done.stderr or done.stdout).strip()[:500]


def _key(handoff_id: int) -> str:
    return f"handoff_terminal:{handoff_id}"


def terminal(lab: Lab, handoff_id: int) -> dict[str, Any]:
    """Return what Crossvet keeps about a Herdr handoff's terminal ({} for a builtin handoff)."""
    raw = lab.get(_key(handoff_id))
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _submit_herdr(lab: Lab, hc: str, agent: str, task: str, folder: Path, command: list[str], timeout: float, wait: bool) -> int:
    handoff_id = lab.add_handoff(agent, task, str(folder))
    code, data, error = _hc(hc, "run", "--bg", "--json", "--outlive-parent", "--name", f"crossvet-{handoff_id}",
                            "--cwd", str(folder), "--label", f"crossvet-handoff={handoff_id}", "--", *command)
    address = str(data.get("address") or "")
    if code != 0 or not address:
        lab.finish_handoff(handoff_id, "failed", f"Herdr did not start it: {error or 'no terminal address in the reply'}", 0.0)
        return handoff_id
    lab.put(_key(handoff_id), json.dumps({"address": address, "started": time.time(), "timeout": timeout, "state": ""}))
    if wait:
        deadline = time.monotonic() + timeout + HC_SECONDS
        while sync(lab, handoff_id) and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)
    return handoff_id


def sync(lab: Lab, handoff_id: int) -> bool:
    """Bring a Herdr handoff up to date from Herdr; return whether it is still running."""
    row, kept = lab.handoff(handoff_id), terminal(lab, handoff_id)
    if row is None or row["status"] != "running" or not kept.get("address"):
        return False
    hc = shutil.which("hc")
    if not hc:
        return True  # nothing can be learned without hc; the record stays as it is
    address, elapsed = kept["address"], max(0.0, time.time() - float(kept.get("started") or time.time()))
    code, data, error = _hc(hc, "get", "--json", address)
    if code != 0 or not data:
        if "not_found" in error or code == 3:
            lab.finish_handoff(handoff_id, "lost", f"its Herdr terminal {address} is gone", elapsed)
            return False
        return True  # Herdr did not answer: try again later rather than guess
    finished = data.get("state") == "finished" or data.get("exit_code") is not None
    if not finished and elapsed > float(kept.get("timeout") or TIMEOUT_SECONDS):
        _hc(hc, "kill", "--json", address)
        lab.finish_handoff(handoff_id, "timed out", f"stopped after {float(kept['timeout']):g} s\n\n{_read(hc, address)}", elapsed)
        return False
    if not finished:
        state = str((data.get("status") or {}).get("state") or "")
        if state != kept.get("state"):
            lab.put(_key(handoff_id), json.dumps({**kept, "state": state}))
        return True
    exit_code = data.get("exit_code")
    status = "done" if exit_code == 0 else f"failed (exit {exit_code})" if exit_code is not None else "failed (ended without an exit code)"
    created, ended = data.get("created_ms"), data.get("finished_ms")
    seconds = (ended - created) / 1000 if isinstance(created, int | float) and isinstance(ended, int | float) and ended >= created else elapsed
    lab.finish_handoff(handoff_id, status, _read(hc, address), seconds)
    return False


def _read(hc: str, address: str) -> str:
    code, data, error = _hc(hc, "read", "--json", "--lines", str(READ_LINES), address)
    if code != 0:
        return f"(Herdr could not read {address}: {error})"
    return str(data.get("text") or "").rstrip() + "\n"


def stop(lab: Lab, handoff_id: int) -> str:
    """End a running Herdr handoff and keep what it wrote so far."""
    row, kept = lab.handoff(handoff_id), terminal(lab, handoff_id)
    if row is None:
        return f"no handoff #{handoff_id}"
    if not kept.get("address"):
        return f"handoff #{handoff_id} runs inside Crossvet and ends with its time limit; only a Herdr handoff can be stopped"
    if not sync(lab, handoff_id):
        return describe(lab, handoff_id)
    hc = shutil.which("hc")
    if not hc:
        return "Herdr's hc command is not installed on this computer, so the handoff can't be stopped from here"
    code, _, error = _hc(hc, "kill", "--json", kept["address"])
    if code != 0:
        return f"Herdr did not stop {kept['address']}: {error}"
    lab.finish_handoff(handoff_id, "stopped", _read(hc, kept["address"]), max(0.0, time.time() - float(kept.get("started") or time.time())))
    return describe(lab, handoff_id)


def describe(lab: Lab, handoff_id: int, with_result: bool = False) -> str:
    """Return a handoff's status (and output) as plain text."""
    sync(lab, handoff_id)
    row = lab.handoff(handoff_id)
    if row is None:
        return f"no handoff #{handoff_id}"
    kept = terminal(lab, handoff_id)
    took = f", {row['seconds']:.0f} s" if row["seconds"] else ""
    status = row["status"]
    if status == "running" and kept.get("state"):
        status += " (blocked: the agent is waiting for you)" if kept["state"] == "blocked" else f" ({kept['state']})"
    head = f"handoff #{row['id']} to {row['agent']} in {row['cwd']}: {status}{took}"
    if kept.get("address"):
        head += f"\nHerdr terminal {kept['address']}" + (f": watch or take over with `hc attach {kept['address']}`" if row["status"] == "running" else "")
    if not with_result:
        return head
    return head + ("\n\n" + row["result"] if row["result"] else "\n\n(no output yet)")
