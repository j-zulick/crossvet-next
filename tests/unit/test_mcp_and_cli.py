"""The MCP tools, the command line, and the 1.x spellings."""

from __future__ import annotations

import json

import pytest

from crossvet import cli, mcp_server
from crossvet.core import Crossvet
from crossvet.providers import ProviderError

Q = "Summarize this listing in one line: 2020 Ford F-150 XLT, 41,000 mi, $34,500, Sarasota."


TOOLS = sorted(["ask", "ask_model", "challenge", "compare_models", "decide_claim", "explain_route", "handoff_result", "handoff_status",
                "handoff_submit", "leaderboard", "list_models", "load_context", "rate_answer", "recent_turns", "review_diff", "save_note",
                "search_memory"])


def test_the_named_model_mcp_tools(cv, fake):
    tools = mcp_server.tools(cv)
    assert sorted(tools) == TOOLS
    assert "anthropic:claude-opus-5-5 (claude)" in tools["list_models"]()
    fake.on("openai:gpt-6-luna", "2020 F-150 XLT, 41k mi, $34,500.")
    text = tools["ask_model"](Q, model="luna", system="Be brief.")
    assert text.startswith("2020 F-150 XLT") and "[crossvet: openai:gpt-6-luna" in text
    assert fake.calls[-1][1][0] == {"role": "system", "content": "Be brief."}
    recent = tools["recent_turns"](5)
    assert "[openai:gpt-6-luna]" in recent and "question via mcp" in recent


def test_mcp_ask_reports_problems_as_text(cv, fake):
    tools = mcp_server.tools(cv)
    assert "Crossvet could not get an answer from nope" in tools["ask_model"](Q, model="nope")
    fake.on("openai:gpt-6.1-sol", ProviderError("HTTP 500"))
    assert "HTTP 500" in tools["ask_model"](Q, model="gpt")
    assert "limit" in tools["ask_model"]("x" * (mcp_server.MAX_TEXT + 1))
    assert mcp_server.tools(Crossvet(cv.config, type(cv.store)()))["recent_turns"]() == "No turns yet."


def test_the_mcp_server_registers_every_tool(cv):
    import asyncio

    server = mcp_server.build_server(cv)
    names = sorted(t.name for t in asyncio.run(server.list_tools()))
    assert names == TOOLS


def test_mcp_http_stays_on_this_computer(capsys):
    assert mcp_server.main(http=True, host="0.0.0.0") == 2


@pytest.mark.parametrize(("old", "new"), [("routes", "tune"), ("feedback", "rate"), ("learn", "tune")])
def test_renamed_1x_commands_point_to_the_new_name(old, new, capsys):
    assert cli.main(["chat", old]) == 1
    assert f"crossvet {new}" in capsys.readouterr().err


def test_1x_spellings_of_route_bench_and_compare_work_again():
    assert cli.normalize(["chat", "route", "Fix it"]) == ["route", "Fix it"]
    assert cli.normalize(["chat", "bench", "--limit", "1"]) == ["bench", "--limit", "1"]
    assert cli.normalize(["chat", "backup", "x"]) == ["backup", "x"]


def test_1x_spellings_of_kept_commands_still_work():
    assert cli.normalize(["chat", "start", "--no-serve"]) == ["start", "--no-serve"]
    assert cli.normalize(["chat", "mcp"]) == ["mcp"]
    assert cli.normalize(["chat", "--version"]) == ["--version"]
    assert cli.normalize(["chat", "-m", "gpt"]) == ["chat", "-m", "gpt"]
    assert cli.normalize(["chat"]) == ["chat"]


def test_version_and_help(capsys):
    with pytest.raises(SystemExit) as done:
        cli.main(["chat", "--version"])
    assert done.value.code == 0 and capsys.readouterr().out.startswith(f"crossvet {cli.__version__}")
    assert cli.main([]) == 0 and "crossvet start" in capsys.readouterr().out


def test_start_without_keys_says_what_to_add(capsys):
    assert cli.main(["start", "--no-serve"]) == 1
    assert "set at least one key" in capsys.readouterr().err


def test_start_prints_every_apps_settings(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    assert cli.main(["start", "--no-serve"]) == 0
    out = capsys.readouterr().out
    for text in ("http://127.0.0.1:8787/v1", "provider: custom", "claude mcp add --scope user crossvet",
                 "codex mcp add crossvet", '"mcpServers"', "anthropic:claude-sonnet-5-5"):
        assert text in out
    t3 = json.loads(out.split("~/.t3/userdata/settings.json\n")[1].splitlines()[0])["mcpServers"]["crossvet"]
    assert t3["enabled"] is True and t3["transport"]["type"] == "stdio" and t3["transport"]["args"] == ["mcp"]


def test_restore_help_names_everything_it_replaces(capsys):
    with pytest.raises(SystemExit):
        cli.main(["restore", "--help"])
    text = capsys.readouterr().out
    assert "notes" in text and "ratings" in text and "turns" in text


def test_init_writes_a_file_and_will_not_overwrite(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    target = tmp_path / "c.toml"
    assert cli.main(["init", "--path", str(target)]) == 0
    assert 'default_model = "openai:gpt-6.1-terra"' in target.read_text()
    assert cli.main(["init", "--path", str(target)]) == 1
    monkeypatch.setenv("CROSSVET_CONFIG", str(target))
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "log.db"))
    assert cli.main(["doctor"]) == 0
    assert "ok" in capsys.readouterr().out


def test_doctor_points_out_1x_leftovers(monkeypatch, tmp_path, capsys):
    (tmp_path / "crossvet-chat.toml").write_text("[slots]\n")
    monkeypatch.setenv("CROSSVET_CHAT_TOKEN", "x")
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "log.db"))
    assert cli.main(["doctor"]) == 1  # no keys
    out = capsys.readouterr().out
    assert "1.x settings file" in out and "CROSSVET_CHAT_TOKEN" in out and "add a key" in out


def test_ask_cost_and_log_from_the_terminal(monkeypatch, tmp_path, capsys, fake):
    from crossvet import core

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "log.db"))
    real = core.Crossvet.__init__
    monkeypatch.setattr(core.Crossvet, "__init__", lambda self, *a, **k: real(self, *a, streamer=fake.stream, **k))
    fake.on("openai:gpt-6-luna", "One line.")
    assert cli.main(["ask", "-m", "luna", Q]) == 0
    captured = capsys.readouterr()
    assert captured.out == "One line." and "openai:gpt-6-luna" in captured.err
    assert cli.main(["cost"]) == 0 and "openai:gpt-6-luna" in capsys.readouterr().out
    assert cli.main(["log", "-n", "2"]) == 0 and "One line." in capsys.readouterr().out
    assert cli.main(["ask", "-m", "nope", Q]) == 1


def test_terminal_chat_switches_models(monkeypatch, tmp_path, capsys, fake):
    from crossvet import core

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "log.db"))
    real = core.Crossvet.__init__
    monkeypatch.setattr(core.Crossvet, "__init__", lambda self, *a, **k: real(self, *a, streamer=fake.stream, **k))
    lines = iter(["hello", "/model sol", "/model nope", "again", "/cost", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert cli.main(["chat"]) == 0
    assert [m for m, _ in fake.calls] == ["openai:gpt-6.1-terra", "openai:gpt-6.1-sol"]
    assert [m["content"] for m in fake.calls[1][1]] == ["hello", "ok", "again"]
    out = capsys.readouterr().out
    assert "unknown model 'nope'" in out and "This conversation:" in out and "now talking to openai:gpt-6.1-sol" in out


def test_the_tools_tell_the_agent_to_show_an_answer_the_user_asked_for(cv, fake):
    import asyncio

    server = mcp_server.build_server(cv)
    listed = {t.name: t for t in asyncio.run(server.list_tools())}
    for text in (listed["ask"].description, listed["ask_model"].description, server.instructions):
        said = " ".join(text.split())
        assert "If the user asked Crossvet to answer something, show them the " in said and "word for word, including" in said
        assert "one step of a larger task, use it as needed." in said and "never write that last line yourself." in said
    told = [n for n, t in listed.items() if "word for word" in (t.description or "")]
    assert sorted(told) == ["ask", "ask_model"]
    # what the tools return is as before: the answer, an empty line and the footer; an error has no footer
    fake.on("openai:gpt-6-luna", "Three questions.")
    tools = mcp_server.tools(cv)
    answer = tools["ask_model"](Q, model="luna")
    assert answer.startswith("Three questions.\n\n[crossvet: openai:gpt-6-luna") and answer.endswith("]")
    assert tools["ask_model"](Q, model="nope").startswith("Crossvet could not get an answer from nope: ")
    long = "x" * (mcp_server.MAX_TEXT + 1)
    assert tools["ask_model"](long) == "The request is 60,001 characters; the limit is 60,000. Shorten it."
