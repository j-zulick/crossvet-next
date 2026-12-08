"""Tell the terminal what Crossvet is doing: working, idle, or blocked on you.

Crossvet writes OSC 7501 (the Program Status Protocol) to the terminal it runs in. A terminal or an
agent runner that reads it (Herdr, Ghostty) can then show "working" while a model answers and
"needs you" when a spend cap or a refused key stops a call. Other terminals ignore the sequence.

Nothing is written unless the stream is a terminal, and ``CROSSVET_STATUS=0`` turns it off.
The message is sent base64-encoded, as the protocol asks, and never holds a prompt or an answer.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess  # noqa: S404 - runs `hc --version` with fixed arguments, without a shell
import sys
from typing import TextIO

APP = "crossvet"
STATES = {"working", "idle", "done", "blocked", "error", "clear"}
KINDS = {"permission", "question", "auth"}
MAX_MESSAGE = 200


def enabled(stream: TextIO | None = None) -> bool:
    """Return whether status is written: the stream is a terminal and the setting is not off."""
    if os.environ.get("CROSSVET_STATUS", "").strip().lower() in ("0", "off", "false", "no"):
        return False
    stream = stream or sys.stdout
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def sequence(state: str, kind: str = "", message: str = "") -> str:
    """Return the OSC 7501 report for a state (``clear`` removes the status)."""
    if state not in STATES:
        raise ValueError(f"unknown status {state!r}: use {', '.join(sorted(STATES))}")
    fields = [f"state={state}"]
    if state == "blocked" and kind in KINDS:
        fields.append(f"kind={kind}")
    if state != "clear":
        fields.append(f"app={APP}")
        if message:
            fields.append("msg=" + base64.b64encode(message[:MAX_MESSAGE].encode()).decode())
    return "\x1b]7501;" + ":".join(fields) + "\x1b\\"


def report(state: str, kind: str = "", message: str = "", stream: TextIO | None = None) -> bool:
    """Write the report if status is on; return whether it was written. Never raises on a closed stream."""
    stream = stream or sys.stdout
    if not enabled(stream):
        return False
    try:
        stream.write(sequence(state, kind, message))
        stream.flush()
    except (OSError, ValueError):
        return False
    return True


def stopped(exc: BaseException, stream: TextIO | None = None) -> bool:
    """Report why a call did not answer: blocked for a cap or a refused account, error for anything else."""
    from crossvet.core import BudgetExceeded
    from crossvet.providers import AccountError

    if isinstance(exc, BudgetExceeded):
        return report("blocked", message="a spend cap stopped the call", stream=stream)
    if isinstance(exc, AccountError):
        return report("blocked", "auth", "a provider refused the key, credit or billing", stream=stream)
    return report("error", message="the model did not answer", stream=stream)


def herdr() -> tuple[str, str]:
    """Return (path, version line) of the Herdr core command ``hc`` on this computer, or ("", "")."""
    path = shutil.which("hc") or ""
    if not path:
        return "", ""
    try:
        done = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5, check=False)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired):
        return path, ""
    return path, (done.stdout or done.stderr).strip().splitlines()[0] if (done.stdout or done.stderr).strip() else ""
