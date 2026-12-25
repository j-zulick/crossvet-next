"""The place a router plugs in: it suggests, Crossvet decides; missing, broken or slow, it never holds up a request."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from crossvet import cli, mcp_server, multi, plugin, routing, score, server
from crossvet.config import parse
from crossvet.core import BudgetExceeded
from crossvet.providers import AccountError, Outage, ProviderError, Reply

LUNA, HAIKU = "openai:gpt-6-luna", "anthropic:claude-haiku-5-5"
SONNET, TERRA = "anthropic:claude-sonnet-5-5", "openai:gpt-6.1-terra"
OPUS, SOL, GEMMA = "anthropic:claude-opus-5-5", "openai:gpt-6.1-sol", "ollama:gemma3"
UNPRICED = "openrouter:some/model"
SLOTS = {"quick": [LUNA, HAIKU], "balanced": [SONNET, TERRA], "strong": [OPUS, SOL], "private": [GEMMA]}
WRITE = "Write a short email to the team."  # writing -> balanced
WAYS = pytest.mark.parametrize("how", ["ask", "relay", "relay_stream"])


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(name, "x")


def ask(text):
    return [{"role": "user", "content": text}]


def through(cv, how, name, messages, thread="t", **extra):
    if how == "ask":
        return cv.ask(name, messages, thread=thread)
    if how == "relay":
        return cv.relay(name, {"messages": messages, **extra}, thread=thread)[1]
    return list(cv.relay_stream(name, {"messages": messages, **extra}, thread=thread))[-1]


def called(fake):
    return [c[0] for c in fake.calls] + [r[0] for r in fake.relayed]


class Entry:
    def __init__(self, name, make):
        self.name, self.make = name, make

    def load(self):
        if isinstance(self.make, BaseException):
            raise self.make
        return self.make


@pytest.fixture
def plugged(make, monkeypatch):
    """Build a Crossvet whose plug-in "mine" suggests what the test says (a dict or a function); it records what it was sent."""

    def build(says=None, *, entry=None, name="mine", slots=None, router=None, **changes):
        seen = []

        class Router:
            api = 1

            def suggest(self, request, ask):
                seen.append((json.loads(json.dumps(request)), ask))
                return says(request, ask) if callable(says) else says

        monkeypatch.setattr(plugin, "entry_points", lambda group: [Entry("mine", entry or (lambda options, history: Router()))]
                            if group == "crossvet.routers" else [])
        cv = make(slots=slots or SLOTS, router={"plugin": name, "ranker_timeout": 5, **(router or {})}, **changes)
        cv.seen = seen
        return cv

    return build


# --- P1: without a plug-in nothing changes ---

def test_without_a_plugin_nothing_is_loaded(make, monkeypatch):
    def never(**_):
        raise AssertionError("the plug-in loader ran")

    monkeypatch.setattr(plugin, "entry_points", never)
    monkeypatch.setattr(plugin.Plugin, "__init__", never)
    cv = make(slots=SLOTS)
    assert cv.ask("auto", ask(WRITE)).model == SONNET and cv._plugin is None


def test_routes_without_settings_are_those_of_1_0_13():
    slots = {"quick": [LUNA, HAIKU], "balanced": [SONNET, TERRA], "strong": [OPUS, SOL], "long": [SOL], "vision": [SOL],
             "reviewer": [SOL], "private": [GEMMA]}
    texts = ["What is the capital of Peru?", WRITE, "Fix the race condition in this Go worker pool", "Summarize this: the lot sold six trucks.",
             "Review this plan for flaws", "My neighbour's boat keeps drifting.", "Translate hello into Spanish", "Prove it step by step",
             "What is the latest news on trucks?", "Extract the names as JSON", "[private] my note", "this is confidential",
             "SSN " + "-".join(("123", "45", "6789")), " ", "lorem " * 400, "word " * 13000]
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}
    recorded = json.loads((Path(__file__).parent / "routes_1_0_13.json").read_text())
    assert len(recorded) == 160
    for key, (slot, kind, ladder) in recorded.items():
        name, i, with_image = key.split("|")
        content = [{"type": "text", "text": texts[int(i)]}, image] if with_image == "1" else texts[int(i)]
        d = routing.decide(parse({"slots": slots}), [{"role": "user", "content": content}], name)
        assert (d.slot, d.kind, d.ladder) == (slot, kind, ladder), key


# --- what a suggestion does ---

@WAYS
def test_a_suggestion_is_used_and_recorded(plugged, fake, how):
    cv = plugged({"slot": "strong", "order": [SOL], "reason": "you like Sol for email"})
    answer = through(cv, how, "auto", ask(WRITE))
    assert answer.model == SOL and called(fake) == [SOL]
    decision = cv.lab.decision(turn_id=answer.turn_id)
    assert (decision["slot"], decision["ladder"]) == ("strong", [SOL, OPUS])
    assert "the router plug-in mine chose the strong slot: you like Sol for email" in decision["reason"]


def test_what_a_plugin_is_told(plugged):
    cv = plugged(None, capabilities={TERRA: {"tools": False}})
    tools = [{"type": "function", "function": {"name": "look", "parameters": {}}}]
    cv.relay("auto", {"messages": ask(WRITE), "tools": tools, "max_tokens": 77})
    [(request, _)] = cv.seen
    assert set(request) == {"api", "text", "kind", "difficulty", "slot", "goal", "wants_json", "preview", "time_limit", "ladders", "prices",
                            "routes", "failures", "needs", "input_tokens", "output_tokens"}
    assert (request["api"], request["text"], request["kind"], request["slot"], request["preview"]) == (1, WRITE, "writing", "balanced", False)
    assert request["needs"] == ["tools"] and request["output_tokens"] == 77 and request["input_tokens"] > 8
    assert request["ladders"] == {"balanced": [SONNET, OPUS, SOL], "quick": [LUNA, HAIKU, SONNET, OPUS, SOL], "strong": [OPUS, SOL]}
    assert request["prices"][OPUS] == [4.0, 20.0] and GEMMA not in json.dumps(request)


def test_only_the_chosen_slot_is_offered_when_something_else_chose_it(plugged):
    cv = plugged(None, slots={**SLOTS, "vision": [SOL], "long": [SOL], "reviewer": [SOL]}, router={"long_chars": 500})
    image = [{"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]}]
    for name, messages, slot in (("crossvet/quick", ask(WRITE), "quick"), ("crossvet/cheapest", ask(WRITE), "balanced"), ("auto", image, "vision"),
                                 ("auto", ask("word " * 200), "long"), ("auto", ask("Review this plan"), "reviewer")):
        cv.decide(name, messages)
        assert list(cv.seen[-1][0]["ladders"]) == [slot]
    cv.lab.set_route_status(cv.lab.propose_route("writing", TERRA, "", "test"), "accepted")
    cv.decide("auto", ask(WRITE))
    assert cv.seen[-1][0]["ladders"] == {"balanced": [TERRA, SONNET, OPUS, SOL]}
    scores = plugged(None, router={"use": "scores"})
    scores.decide("auto", ask(WRITE))
    assert list(scores.seen[-1][0]["ladders"]) == ["balanced"]


def test_the_ladder_is_the_slots_own_and_is_cut_after_ordering(plugged, make):
    for slot in ("quick", "balanced", "strong"):
        assert plugged({"slot": slot}).decide("auto", ask(WRITE)).ladder == make(slots=SLOTS).decide(f"crossvet/{slot}", ask(WRITE)).ladder
    cv = plugged({"slot": "quick", "order": [SOL]}, router={"max_steps": 1})
    assert cv.decide("auto", ask(WRITE)).ladder == [SOL, LUNA]  # Sol is fifth on the quick ladder
    assert plugged({"slot": "quick"}, router={"escalate": False}).decide("auto", ask(WRITE)).ladder == [LUNA]


# --- P2, P3: a plug-in that is missing or broken ---

class Old:
    api = 2

    def suggest(self, request, ask):
        raise AssertionError("never asked")


@pytest.mark.parametrize(("changes", "says"), [
    ({"name": "other"}, "is not installed"), ({"entry": ImportError("no module")}, "could not start (ImportError: no module)"),
    ({"entry": lambda options, history: 1 / 0}, "could not start (ZeroDivisionError"), ({"entry": SystemExit(3)}, "could not start (SystemExit"),
    ({"entry": lambda options, history: Old()}, "does not speak plug-in version 1"), ({"entry": lambda options, history: None}, "does not speak")])
def test_a_plugin_that_cannot_start_changes_nothing(plugged, fake, changes, says):
    cv = plugged(None, **changes)
    answer = cv.ask("auto", ask(WRITE))
    assert answer.model == SONNET and says in answer.decision["reason"] and "own order is kept" in answer.decision["reason"]
    assert says in plugin.Plugin(cv.config, lambda limit=0, rated=False: []).trouble()


class Trap(dict):
    def get(self, key, default=None):
        raise KeyError(key)


class BadName(str):
    __hash__ = None  # type: ignore[assignment]


def raises(exc):
    def says(request, ask):
        raise exc
    return says


@pytest.mark.parametrize("says", [raises(ValueError("x")), raises(SystemExit(1)), raises(KeyboardInterrupt()), Trap(slot="strong"), "strong", ["strong"], 7, True])
def test_a_plugin_that_fails_or_answers_nonsense_changes_nothing(plugged, says):
    answer = plugged(says).ask("auto", ask(WRITE))
    assert answer.decision["ladder"] == [SONNET, TERRA, OPUS] and "own order is kept" in answer.decision["reason"]


@pytest.mark.parametrize("says", [None, {}, {"slot": "turbo"}, {"slot": ["strong"]}, {"slot": "private"}, {"slot": BadName("turbo"), "order": [BadName("x")]}, {"order": SONNET}, {"order": 5},
                                  {"order": [None, 3, ["x"], {}]}, {"order": [SONNET, SONNET]}, {"order": [""] * 3_000_000}, {"unknown": 1}, {"reason": 5}])
def test_the_parts_that_make_no_sense_are_ignored(plugged, says):
    decision = plugged(says).decide("auto", ask(WRITE))
    assert (decision.slot, decision.ladder) == ("balanced", [SONNET, TERRA, OPUS])


def test_changing_the_request_changes_nothing(plugged):
    def says(request, ask):
        request["ladders"]["balanced"][:] = [GEMMA]
        request["ladders"]["turbo"] = [GEMMA]
        request["prices"].clear()
        request["routes"]["writing"] = "strong"
        return {"slot": "turbo", "order": [GEMMA]}

    cv = plugged(says)
    for _ in range(2):
        decision = cv.decide("auto", ask(WRITE))
        assert decision.ladder == [SONNET, TERRA, OPUS] and decision.dropped == [GEMMA]


@WAYS
@pytest.mark.parametrize("reason", ["\ud800 broken", "two\nlines\x00\x1b[31m", "x" * 1_000_000, 5, None])
def test_any_reason_can_be_recorded(plugged, how, reason):
    cv = plugged({"slot": "strong", "reason": reason, "order": ["\ud800"]})
    answer = through(cv, how, "auto", ask(WRITE))
    kept = cv.lab.decision(turn_id=answer.turn_id)["reason"]
    assert answer.model == OPUS and "\n" not in kept and "\x1b" not in kept and len(kept) < 400


def test_doctor_reports_a_broken_plugin(plugged, monkeypatch, capsys, tmp_path):
    plugged({})
    for name, says in (("mine", "router plug-in mine: ok"), ("other", "router plug-in other: is not installed")):
        path = tmp_path / "crossvet.toml"
        path.write_text(f'default_model = "{SONNET}"\n[router]\nplugin = "{name}"\n')
        monkeypatch.setenv("CROSSVET_CONFIG", str(path))
        assert cli.main(["doctor"]) == (0 if name == "mine" else 1)
        assert says in capsys.readouterr().out


# --- P4: a slow plug-in ---

def test_a_slow_plugin_is_left_behind(plugged, fake):
    go, late = threading.Event(), []

    def says(request, ask):
        go.wait(20)
        try:
            ask and ask(LUNA, [{"role": "user", "content": "hi"}])
        except TimeoutError as exc:
            late.append(exc)
        return {"slot": "strong"}

    cv = plugged(says, router={"ranker_timeout": 0.2})
    first = cv.ask("auto", ask(WRITE))
    assert first.model == SONNET and "took longer than 0.2 s" in first.decision["reason"]
    started = time.monotonic()
    for _ in range(50):
        assert cv.decide("auto", ask(WRITE)).model == SONNET
    assert time.monotonic() - started < 2 and len(cv.seen) == 1
    assert sum(t.name == "crossvet-router" for t in threading.enumerate()) == 1
    go.set()
    for t in cv._plugin._running:
        t.join(5)
    assert late and LUNA not in called(fake)  # its model call came too late and was refused
    assert cv.decide("auto", ask(WRITE)).model == OPUS  # it is asked again once it has returned


def test_a_plugin_that_never_starts_holds_up_nothing(plugged):
    stop = threading.Event()
    cv = plugged(None, entry=lambda options, history: stop.wait(20), router={"ranker_timeout": 0.3})
    times, threads = [], []

    def one():
        started = time.monotonic()
        assert cv.ask("auto", ask(WRITE)).model == SONNET
        times.append(time.monotonic() - started)

    threads = [threading.Thread(target=one) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    one()
    assert len(times) == 6 and max(times) < 2 and times[-1] < 0.25
    stop.set()


def test_the_command_line_exits_with_a_stuck_plugin(tmp_path):
    package = tmp_path / "site"
    (package / "stuck-1.0.dist-info").mkdir(parents=True)
    (package / "stuck-1.0.dist-info" / "METADATA").write_text("Metadata-Version: 2.1\nName: stuck\nVersion: 1.0\n")
    (package / "stuck-1.0.dist-info" / "entry_points.txt").write_text("[crossvet.routers]\nstuck = stuck:make\n")
    (package / "stuck.py").write_text("import time\nclass R:\n    api = 1\n    def suggest(self, request, ask):\n        time.sleep(60)\n"
                                      "def make(options, history):\n    return R()\n")
    (tmp_path / "crossvet.toml").write_text('[slots]\nbalanced = ["ollama:gemma3"]\n[router]\nplugin = "stuck"\nranker_timeout = 0.5\n')
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "PYTHONPATH": os.pathsep.join([str(package), str(Path(plugin.__file__).parents[1])]),
           "CROSSVET_CONFIG": str(tmp_path / "crossvet.toml"), "CROSSVET_DB": str(tmp_path / "chat.db")}

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.dumps({"choices": [{"message": {"content": "Dear team"}, "finish_reason": "stop"}], "usage": {}}).encode()
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Model) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        env["OLLAMA_BASE_URL"] = f"http://127.0.0.1:{httpd.server_port}/v1"
        run = "import sys; from crossvet.cli import main; sys.exit(main(sys.argv[1:]))"
        for command, says in (("ask", "Dear team"), ("why", "stuck took longer than 0.5 s")):
            words = [command, "-m", "auto", WRITE] if command == "ask" else [command]
            done = subprocess.run([sys.executable, "-c", run, *words], env=env, capture_output=True, text=True, timeout=30)  # noqa: S603
            assert done.returncode == 0 and says in done.stdout, done.stderr
        httpd.shutdown()


# --- P5, P10: what it may not do ---

@WAYS
def test_a_model_it_may_not_use_is_never_called(plugged, fake, how):
    dear = "anthropic:claude-fable-5-2"
    cv = plugged({"slot": "strong", "order": [GEMMA, dear, SOL, "nonsense", OPUS]}, slots={**SLOTS, "strong": [dear, SOL, OPUS]},
                 capabilities={SOL: {"tools": False, "images": False}}, limits={"max_usd_per_call": 0.03})
    image = [{"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]}]
    answer = through(cv, how, "auto", [*image, *ask(WRITE)])
    assert answer.model == OPUS and called(fake) == [OPUS]
    assert set(answer.decision["dropped"]) == {GEMMA, dear, SOL, "nonsense"}


@pytest.mark.parametrize("limits", [{"max_usd_per_day": 5}, {"max_usd_per_call": 0.5}])
def test_an_unpriced_model_is_not_moved_forward_while_a_cap_is_set(plugged, make, limits):
    slots = {"quick": [LUNA], "balanced": [SONNET, UNPRICED, GEMMA]}
    cv = plugged({"order": [UNPRICED]}, slots=slots, limits=limits)
    decision = cv.decide("auto", ask(WRITE))
    assert decision.ladder == [SONNET, UNPRICED, GEMMA] and "has no price while a cap is set" in decision.reason
    assert plugged({"order": [UNPRICED]}, slots=slots).decide("auto", ask(WRITE)).model == UNPRICED  # no cap, no limit
    assert plugged({"order": [GEMMA]}, slots=slots, limits=limits).decide("auto", ask(WRITE)).model == GEMMA  # on your computer
    other = plugged({"slot": "balanced"}, slots={"quick": [LUNA], "balanced": [UNPRICED, SONNET], "strong": [OPUS]}, limits=limits)
    decision = other.decide("auto", ask("What is the capital of Peru?"))
    assert (decision.slot, decision.model) == ("quick", LUNA)


def test_a_slot_that_cannot_answer_is_not_offered(plugged, monkeypatch, fake):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    for strong, extra in (([OPUS], {"capabilities": {OPUS: {"context": 10}}}), ([OPUS], {"limits": {"max_usd_per_call": 0.016}}), ([UNPRICED], {})):
        cv = plugged({"slot": "strong"}, slots={"balanced": [SONNET], "strong": strong, "vision": [SOL], "long": [SOL]}, **extra)
        answer = cv.ask("auto", ask(WRITE))
        assert "strong" not in cv.seen[0][0]["ladders"] and (answer.model, answer.decision["slot"]) == (SONNET, "balanced")
    cv = plugged({"slot": "quick"}, limits={"max_usd_per_call": 0.00001})
    with pytest.raises(BudgetExceeded):  # everything is over the cap: refused as before, and the plug-in is not asked
        cv.ask("auto", ask(WRITE))
    assert cv.seen == []


@WAYS
def test_a_model_you_name_never_meets_the_plugin(plugged, fake, how):
    cv = plugged({"slot": "strong", "order": [OPUS]})
    assert through(cv, how, "sonnet", ask(WRITE)).model == SONNET and cv.seen == [] and cv._plugin is None


# --- P7: nothing private ---

@pytest.mark.parametrize("private_auto", [True, False])
def test_nothing_private_reaches_the_plugin(plugged, fake, private_auto, monkeypatch):
    from starlette.testclient import TestClient

    from crossvet import serpvet

    cv = plugged({"slot": "strong"}, router={"private_auto": private_auto})
    note = "[private] the boat"
    said = {"role": "assistant", "content": "fine"}
    cv.ask("auto", ask(note))
    cv.ask("crossvet/private", ask(WRITE), thread="chosen")
    cv.ask("auto", [*ask(note), said, *ask(WRITE)])
    cv.relay("auto", {"messages": ask(WRITE), "metadata": {"note": note}})
    list(cv.relay_stream("auto", {"messages": [*ask(WRITE), {"role": "tool", "tool_call_id": "c", "content": note}]}))
    source = serpvet.Source(n=1, title="t", url="https://example.com", text=note)
    cv.ask("auto", ask(WRITE), grounding=serpvet.Grounding(query="q", sources=[source]))
    assert cv.seen == []
    # after an answer to a private request, also when /retry leaves that answer out
    fake.on(GEMMA, "The boat belongs to a neighbour with a long story.")
    client = TestClient(server.create_app(cv, token=""))

    def post(messages):
        return client.post("/v1/chat/completions", json={"model": "auto", "messages": messages}).json()["choices"][0]["message"]["content"]

    monkeypatch.setitem(cv.config.slots, "private", [GEMMA])
    first = cv.ask("crossvet/private", ask(note), thread="p").text
    chat = [*ask("whose boat?"), {"role": "assistant", "content": first}]
    cv.ask("auto", [*chat, *ask(WRITE)], thread="p")
    question = ask("Whose boat is it, and why is it there?")
    reply = client.post("/v1/chat/completions", json={"model": "crossvet/private", "messages": question}).json()
    said_there = reply["choices"][0]["message"]
    before = len(called(fake))
    retried = post([*question, said_there, *ask("/retry")])
    assert reply["crossvet"]["model"] == GEMMA and "crossvet:" in retried and called(fake)[before:] == [GEMMA if private_auto else SONNET]
    assert cv.seen == [] and [t for t in cv.store.recent(100) if t.author == "router"] == []


# --- P8: a model call of its own ---

def asking(model=LUNA, content="Sort this.", times=1):
    def says(request, ask):
        for _ in range(times):
            answer = ask(model, [{"role": "user", "content": content}])
        return {"slot": answer}
    return says


@WAYS
def test_its_model_call_is_logged_and_counted(plugged, fake, how):
    fake.on(LUNA, Reply(text="strong", model=LUNA, input_tokens=9, output_tokens=1, cost=0.25))
    cv = plugged(asking("luna"))
    answer = through(cv, how, "auto", ask(WRITE))
    [own] = [t for t in cv.store.recent(50) if t.author == "router" and t.role == "assistant"]
    assert answer.model == OPUS and own.cost == 0.25 and own.thread != "t" and cv.store.spent_today() >= 0.25
    cv.lab.rate(own.id, 1)
    assert own.id not in {r["turn"] for r in score.candidates(cv, 50)} | {r["turn"] for r in multi.past_questions(cv, 50)} | \
        {r["turn"] for r in plugin.history(cv)}


@pytest.mark.parametrize(("says", "limits", "error"), [
    (asking(), {"max_usd_per_call": 0.0002}, BudgetExceeded), (asking(UNPRICED), {"max_usd_per_call": 1}, BudgetExceeded),
    (asking(UNPRICED), {"max_usd_per_day": 1}, BudgetExceeded), (asking("auto"), {}, ValueError), (asking("crossvet/quick"), {}, ValueError),
    (asking(content="[private] boat"), {}, routing.PrivateRequest), (asking(content=["x"]), {}, ValueError), (asking(None), {}, ValueError), (asking(""), {}, ValueError)])
@pytest.mark.parametrize("private_auto", [True, False])
def test_what_it_may_not_ask(plugged, fake, says, limits, error, private_auto):
    got = []

    def catching(request, ask):
        try:
            return says(request, ask)
        except Exception as exc:
            got.append(exc)
            raise

    cv = plugged(catching, slots={"balanced": [GEMMA]}, limits=limits, router={"private_auto": private_auto})
    answer = cv.ask("auto", ask(WRITE))
    assert answer.model == GEMMA and called(fake) == [GEMMA] and isinstance(got[0], error), got
    assert not [t for t in cv.store.recent(50) if t.author == "router"]


def test_the_daily_cap_and_the_number_of_calls(plugged, fake):
    cv = plugged(asking(times=4))
    assert cv.ask("auto", ask(WRITE)).model == SONNET and called(fake) == [LUNA] * 3 + [SONNET]
    cv = plugged(asking(GEMMA), limits={"max_usd_per_day": 1})
    cv.store.add_turn("x", "api", "assistant", "a", OPUS, cost=2.0)
    fake.calls.clear()
    with pytest.raises(BudgetExceeded):
        cv.ask("auto", ask(WRITE))
    assert called(fake) == []
    free = plugged(asking(GEMMA), limits={"max_usd_per_day": 1, "max_usd_per_call": 1})
    free.ask("auto", ask(WRITE))
    assert called(fake)[0] == GEMMA  # no price, but it runs on your computer


def test_showing_a_route_calls_no_model(plugged, fake, monkeypatch, capsys):
    cv = plugged(lambda request, ask: {"slot": "strong"} if request["preview"] and ask is None else None)
    assert "strong slot" in mcp_server.tools(cv)["explain_route"](WRITE)
    monkeypatch.setattr(cli, "_cv", lambda: cv)
    monkeypatch.setattr("crossvet.config.load", lambda: cv.config)
    assert cli.main(["route", WRITE]) == 0 and "chose the strong slot" in capsys.readouterr().out
    assert called(fake) == []


# --- P9: providers that just failed ---

@WAYS
def test_outages_are_told_until_the_provider_answers(plugged, fake, how):
    cv = plugged(None)
    fake.script[SONNET] = [Outage("busy"), Reply(text="half", model=SONNET, stop="error"), "fine"]
    through(cv, how, "auto", ask(WRITE))
    assert cv.seen[0][0]["failures"] == {}
    through(cv, how, "sonnet", ask(WRITE))  # cut off by an error: not back yet
    cv.decide("auto", ask(WRITE))
    assert 0 <= cv.seen[-1][0]["failures"]["anthropic"] < 60 and set(cv.seen[-1][0]["failures"]) == {"anthropic"}
    through(cv, how, "sonnet", ask(WRITE))
    cv.decide("auto", ask(WRITE))
    assert cv.seen[-1][0]["failures"] == {}


@pytest.mark.parametrize("exc", [ProviderError("HTTP 400"), AccountError("HTTP 429: insufficient_quota")])
def test_a_bad_request_or_a_refused_account_is_no_outage(make, fake, exc):
    cv = make(slots=SLOTS)
    fake.on(SONNET, exc)
    cv.ask("auto", ask(WRITE))
    assert cv.outages == {}


# --- history ---

def test_history_holds_nothing_private_and_nothing_of_crossvets_own(plugged, fake):
    cv = plugged(None)
    good = cv.ask("auto", ask("My cat sleeps."))
    cv.lab.rate(good.turn_id, 1)
    cv.lab.rate(good.turn_id, -1)
    named = cv.ask("sonnet", ask("My dog sleeps."))
    fake.script[SONNET] = [Outage("busy"), "ok"]
    second = cv.ask("auto", ask("My bird sleeps."))
    cv.ask("auto", ask("[private] my boat"))
    cv.ask("crossvet/private", ask("My fish."), thread="p")
    cv.ask("auto", ask("Anything new?"), thread="p")
    cv.ask(GEMMA, ask("My fox."), thread="q")
    cv.ask("sonnet", ask("Anything else?"), thread="q")
    for app in ("judge", "compare", "router", "shadow"):
        cv.ask("sonnet", ask("internal"), app=app)
    token = "gh" + "p_" + "a1B2" * 9
    fine = json.dumps({"private": ""})
    for question, answer, meta in ((f"use {token}", "ok", fine), ("hello", f"it is {token}", fine), ("before 1.0.7", "ok", "{}")):
        cv.store.add_turn("old", "api", "user", question)
        cv.store.add_turn("old", "api", "assistant", answer, SONNET, meta=json.loads(meta))
    found = plugin.history(cv)
    assert [f["turn"] for f in found] == [second.turn_id, named.turn_id, good.turn_id]
    assert found[2] == {"turn": good.turn_id, "question": "My cat sleeps.", "model": SONNET, "asked": "auto", "slot": "balanced",
                        "kind": "general", "attempts": 1, "rating": -1, "rules_slot": "balanced"}
    assert found[1]["asked"] == "" and found[0]["attempts"] == 2 and len(plugin.history(cv, 1)) <= 1
    assert plugin.history(cv, rated=True) == [found[2]]


def test_the_plugin_gets_its_options_and_history(plugged):
    got = []

    class Quiet:
        api = 1

        def suggest(self, request, ask):
            return None

    def build(options, history):
        got.append((options, history()))
        return Quiet()

    cv = plugged(entry=build, router={"options": {"a": 1}})
    cv.ask("auto", ask(WRITE))
    assert got == [({"a": 1}, [])]


# --- P11, P12 ---

@pytest.mark.parametrize(("router", "says"), [
    ({"plugin": 3}, r"\[router\] plugin"), ({"plugin": ["x"]}, r"\[router\] plugin"), ({"options": "x"}, r"\[router.options\]"),
    ({"plugin": "x", "ranker": "blockrun"}, "exclude each other")])
def test_bad_settings_are_refused(router, says):
    with pytest.raises(ValueError, match=says):
        parse({"router": router})


def test_many_threads_at_once(plugged):
    cv, wrong = plugged({"slot": "strong"}), []

    def work():
        for _ in range(10):
            if cv.ask("auto", ask(WRITE)).model != OPUS:
                wrong.append(1)

    threads = [threading.Thread(target=work) for _ in range(32)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not wrong and len(cv.seen) == 320


@pytest.mark.parametrize("seconds", [1e10, float("inf"), float("nan")])
def test_a_time_limit_no_clock_can_hold(plugged, seconds):
    cv = plugged({"slot": "strong"}, router={"ranker_timeout": seconds})
    assert cv.config.ranker_timeout == 600 and cv.ask("auto", ask(WRITE)).model == OPUS


@WAYS
def test_an_account_refused_during_its_own_call_moves_on_to_the_next_vendor(plugged, fake, how):
    fake.on(SONNET, AccountError("HTTP 401: bad key"))
    cv = plugged(asking(SONNET), slots={"balanced": [OPUS, TERRA]})
    assert through(cv, how, "auto", ask(WRITE)).model == TERRA and called(fake) == [SONNET, TERRA]
