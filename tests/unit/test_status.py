"""Status reports to the terminal (OSC 7501): the exact bytes, when they are written, and what chat reports."""

from __future__ import annotations

import base64
import io

import pytest

from crossvet import cli, providers, status
from crossvet.core import BudgetExceeded


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_the_report_is_osc_7501_with_the_state_the_app_and_an_encoded_message():
    assert status.sequence("working") == "\x1b]7501;state=working:app=crossvet\x1b\\"
    assert status.sequence("blocked", "auth") == "\x1b]7501;state=blocked:kind=auth:app=crossvet\x1b\\"
    assert status.sequence("clear") == "\x1b]7501;state=clear\x1b\\"
    text = status.sequence("blocked", message="a spend cap stopped the call")
    assert base64.b64decode(text.split("msg=")[1].split("\x1b")[0]).decode() == "a spend cap stopped the call"
    assert "kind=" not in status.sequence("working", "auth")  # a kind only goes with blocked
    with pytest.raises(ValueError, match="unknown status"):
        status.sequence("busy")


def test_nothing_is_written_to_a_pipe_or_when_turned_off(monkeypatch):
    pipe = io.StringIO()
    assert status.report("working", stream=pipe) is False
    assert pipe.getvalue() == ""
    term = Terminal()
    assert status.report("working", stream=term) is True
    monkeypatch.setenv("CROSSVET_STATUS", "0")
    assert status.report("idle", stream=term) is False
    assert term.getvalue() == status.sequence("working")


def test_a_cap_and_a_refused_key_are_blocked_and_other_failures_are_errors():
    for exc, expected in ((BudgetExceeded("cap"), "state=blocked:app"), (providers.AccountError("key"), "state=blocked:kind=auth"),
                          (providers.ProviderError("down"), "state=error")):
        term = Terminal()
        assert status.stopped(exc, stream=term)
        assert expected in term.getvalue()


def test_chat_reports_working_then_idle_and_blocked_on_a_cap(cv, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(status, "report", lambda state, kind="", message="", stream=None: seen.append(state) or True)
    monkeypatch.setattr("crossvet.core.Crossvet", lambda: cv)
    lines = iter(["hello", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _="": next(lines))
    assert cli.main(["chat", "--model", cv.config.default_model]) == 0
    assert seen == ["working", "idle", "clear"]

    seen.clear()
    cv.config.max_usd_per_day = 0.000001
    cv.store.spent_today = lambda: 1.0
    lines = iter(["again", "/quit"])
    assert cli.main(["chat", "--model", cv.config.default_model]) == 0
    assert seen == ["working", "blocked", "clear"]


def test_doctor_names_herdr_when_hc_is_installed(tmp_path, monkeypatch, capsys):
    hc = tmp_path / "hc"
    hc.write_text("#!/bin/sh\necho 'hc 0.1.23'\n")
    hc.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert status.herdr() == (str(hc), "hc 0.1.23")
    monkeypatch.setenv("PATH", "")
    assert status.herdr() == ("", "")
