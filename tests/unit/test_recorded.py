"""The keyless replay: recorded answers through Crossvet's own code, offline, every claim checked."""

from __future__ import annotations

from crossvet import cli, recorded


def test_replay_passes_every_check_without_keys(capsys):
    assert cli.main(["demo"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("RECORDED REPLAY")
    assert "openai:gpt-6.1-sol> 2021 Toyota Tacoma SR5 | 34,210 mi | $31,995 | Sarasota Ford" in out
    assert "[openai:gpt-6.1-sol · 89 in / 139 out · $0.0016 · 3.3 s]" in out
    assert "stopped before the call: anthropic:claude-opus-5-5 could cost up to $0.0064" in out
    assert "no [prices] entry:          price unknown" in out
    assert "[prices] input/output = 0:  $0.0000" in out
    assert "[anthropic:claude-haiku-5-5 · 64 in / 42 out · <$0.0001 · 0.7 s]" in out
    assert "anthropic:claude-haiku-5-5            1 answer  <$0.0001" in out
    assert "FAIL" not in out and "10 of 10 checks passed" in out


def test_tiny_positive_zero_and_unknown_costs_print_differently():
    from crossvet.core import Answer, usd, usd4

    assert usd4(0.0000274) == "<$0.0001" and usd4(0.0) == "$0.0000" and usd4(0.00005) == "$0.0001"
    assert usd4(0.0016) == "$0.0016" and usd(0.0000274) == "<$0.0001" and usd(0.25) == "$0.25"
    footers = {c: Answer(text="", model="m", thread="t", cost=c).footer().split(" · ")[2] for c in (0.0000274, 0.0, None)}
    assert footers == {0.0000274: "<$0.0001", 0.0: "$0.0000", None: "price unknown"}


def test_replay_fails_when_a_tiny_cost_prints_as_free(monkeypatch, capsys):
    monkeypatch.setattr(recorded.Answer, "footer", lambda self: f"{self.model} · 0 in / 0 out · "
                        + ("price unknown" if self.cost is None else f"${self.cost:.4f}") + " · 0.0 s")
    assert recorded.run() == 1
    assert "FAIL  anthropic:claude-haiku-5-5 cost $0.0000274 prints <$0.0001" in capsys.readouterr().out


def test_replay_fails_when_an_unknown_price_counts_as_zero(monkeypatch, capsys):
    monkeypatch.setattr(recorded.Answer, "footer", lambda self: f"{self.model} · 0 in / 0 out · ${self.cost or 0:.4f} · 0.0 s")
    assert recorded.run() == 1
    assert "FAIL  ollama:llama3.2 without a price shows 'price unknown'" in capsys.readouterr().out


def test_replay_fails_when_the_thread_is_not_passed_on(monkeypatch, capsys):
    real = recorded.Crossvet.ask

    def forgetful(self, model, messages, **kw):  # a bug that sends only the latest question
        return real(self, model, messages[-1:], **kw)

    monkeypatch.setattr(recorded.Crossvet, "ask", forgetful)
    assert recorded.run() == 1
    assert "FAIL  openai:gpt-6.1-sol was sent the earlier answer" in capsys.readouterr().out


def test_replay_fails_when_the_cap_does_not_stop_the_call(monkeypatch, capsys):
    monkeypatch.setattr(recorded, "CAP_USD", 1.0)
    assert recorded.run() == 1
    assert "FAIL  the per-call cap stopped the Opus request" in capsys.readouterr().out


def test_replay_writes_nothing_to_the_real_history(tmp_path, monkeypatch):
    db = tmp_path / "chat.db"
    monkeypatch.setenv("CROSSVET_DB", str(db))
    assert recorded.run(write=lambda *_: None) == 0
    assert not db.exists()


def test_doctor_names_the_history_file_and_the_keyless_replay(capsys):
    cli.main(["doctor"])
    out = capsys.readouterr().out
    assert "chat history: " in out and "kept there, on this computer" in out
    assert "crossvet demo" in out
