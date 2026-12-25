"""auto leaves out models that cannot take a request, before it orders or cuts its ladder. Named models are untouched."""

from __future__ import annotations

import re

import pytest

from crossvet import limits, routing, server
from crossvet.config import parse
from crossvet.core import BudgetExceeded

LUNA, HAIKU = "openai:gpt-6-luna", "anthropic:claude-haiku-5-5"
SONNET, TERRA = "anthropic:claude-sonnet-5-5", "openai:gpt-6.1-terra"
OPUS, SOL, GEMMA = "anthropic:claude-opus-5-5", "openai:gpt-6.1-sol", "ollama:gemma3"
UNPRICED = "openrouter:some/model"
SLOTS = {"quick": [LUNA, HAIKU], "balanced": [SONNET, TERRA], "strong": [OPUS, SOL]}
IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 400_000}}
FILE = {"type": "file", "file": {"filename": "a.pdf", "file_data": "data:application/pdf;base64," + "A" * 400_000}}
AUDIO = {"type": "input_audio", "input_audio": {"data": "A" * 400_000, "format": "wav"}}
TOOLS = [{"type": "function", "function": {"name": "look", "description": "d", "parameters": {}}}]
WRITE = "Write a short email to the team."  # writing -> balanced


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(name, "x")


def ask(text, *parts):
    return [{"role": "user", "content": [{"type": "text", "text": text}, *parts] if parts else text}]


def through(cv, how, name, messages, **extra):
    if how == "ask":
        return cv.ask(name, messages)
    if how == "relay":
        return cv.relay(name, {"messages": messages, **extra})[1]
    return list(cv.relay_stream(name, {"messages": messages, **extra}))[-1]


def called(fake):
    return [c[0] for c in fake.calls] + [r[0] for r in fake.relayed]


WAYS = pytest.mark.parametrize("how", ["ask", "relay", "relay_stream"])


# --- what you stated a model can take ---

@WAYS
def test_an_image_in_an_earlier_turn_counts(make, fake, how):
    cv = make(slots=SLOTS, capabilities={SONNET: {"images": False}})
    chat = [*ask("Look at this.", IMAGE), {"role": "assistant", "content": "A truck."}, *ask(WRITE)]
    answer = through(cv, how, "auto", chat)
    assert answer.model == TERRA and called(fake) == [TERRA]
    assert f"left out: {SONNET} does not take images" in answer.decision["reason"]
    assert through(cv, how, "auto", ask(WRITE)).model == SONNET  # without the image nothing changes


@WAYS
def test_a_model_you_name_is_never_left_out(make, fake, how):
    cv = make(slots=SLOTS, capabilities={SONNET: {"images": False, "files": False, "audio": False, "tools": False, "context": 1}})
    assert through(cv, how, "sonnet", ask(WRITE, IMAGE)).model == SONNET and called(fake) == [SONNET]


@WAYS
@pytest.mark.parametrize(("part", "word"), [(FILE, "files"), (AUDIO, "audio")])
def test_files_and_audio(make, fake, how, part, word):
    cv = make(slots={"balanced": [UNPRICED, GEMMA]}, capabilities={UNPRICED: {word: False}})
    answer = through(cv, how, "auto", ask(WRITE, part))
    assert answer.model == GEMMA and f"does not take {word}" in answer.decision["reason"]


@pytest.mark.parametrize("how", ["relay", "relay_stream"])
def test_tools_and_tool_results(make, fake, how):
    cv = make(slots=SLOTS, capabilities={SONNET: {"tools": False}})
    assert through(cv, how, "auto", ask(WRITE), tools=TOOLS).model == TERRA
    call = {"id": "c1", "type": "function", "function": {"name": "look", "arguments": "{}"}}
    history = [*ask(WRITE), {"role": "assistant", "content": None, "tool_calls": [call]},
               {"role": "tool", "tool_call_id": "c1", "content": "done"}]
    assert through(cv, how, "auto", history).model == TERRA
    assert through(cv, how, "auto", ask(WRITE)).model == SONNET


@pytest.mark.parametrize("part", [FILE, AUDIO])
def test_what_crossvet_itself_cannot_send(make, fake, part):
    both = make(slots={"balanced": [SONNET, TERRA]})
    reversed_ = make(slots={"balanced": [TERRA, SONNET]})
    history = [*ask(WRITE, part), {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "look", "arguments": "{}"}}]}, {"role": "tool", "tool_call_id": "c1", "content": "x"}]
    assert both.ask("auto", ask(WRITE, part)).model == TERRA            # asked directly: Anthropic cannot be sent it
    assert reversed_.ask("auto", ask(WRITE, part)).model == TERRA
    assert reversed_.relay("auto", {"messages": history})[1].model == SONNET  # passed through: OpenAI cannot
    assert both.relay("auto", {"messages": history})[1].model == SONNET       # and Anthropic is kept, as before 1.1
    stated = make(slots={"balanced": [SONNET, GEMMA]}, capabilities={SONNET: {"files": False, "audio": False}})
    assert stated.relay("auto", {"messages": history})[1].model == GEMMA


def test_the_context_window_is_the_question_and_the_longest_answer(make):
    text = "Write an email. " + "x" * 3984  # long, so strong; 4,000 characters: 1,001 tokens, and up to 1,000 out
    for size, model in ((2001, OPUS), (2000, SOL)):
        assert make(slots=SLOTS, capabilities={OPUS: {"context": size}}).decide("auto", ask(text)).model == model
    cv = make(slots=SLOTS, capabilities={OPUS: {"context": 2001}})
    assert cv.decide("auto", ask(text), output_tokens=1001).model == SOL
    assert cv.relay("auto", {"messages": ask(text), "tools": TOOLS})[1].model == SOL  # tools are text too


@pytest.mark.parametrize("part", [IMAGE, FILE, AUDIO])
def test_embedded_data_is_not_counted_as_text(part):
    assert limits.read(parse({}), ask("hello", part)).text_tokens < 10


def test_web_sources_count_toward_the_context_window(make):
    from crossvet import serpvet

    cv = make(slots=SLOTS, capabilities={SONNET: {"context": 3000}})
    grounding = serpvet.Grounding(query="q", sources=[serpvet.Source(n=1, title="t", url="https://example.com", text="s" * 20_000)])
    assert cv.ask("auto", ask(WRITE), grounding=grounding).model == TERRA
    assert cv.ask("auto", ask(WRITE)).model == SONNET


def test_limits_come_before_the_cut_and_before_goals_pins_scores_and_orderers(make):
    cv = make(slots=SLOTS, capabilities={SONNET: {"images": False}}, router={"max_steps": 0})
    chat = [*ask("Look.", IMAGE), *ask(WRITE)]
    assert cv.decide("auto", chat).ladder == [TERRA]
    cv.orderer = lambda ladder, task: [SONNET, *ladder]
    decision = cv.decide("auto", chat)
    assert decision.ladder == [TERRA] and decision.dropped == [SONNET]
    route = cv.lab.propose_route("writing", SONNET, "", "test")
    cv.lab.set_route_status(route, "accepted")
    assert cv.decide("auto", chat).model == TERRA and cv.decide("crossvet/best", chat).model == TERRA
    scores = make(slots=SLOTS, capabilities={SONNET: {"images": False}}, router={"use": "scores", "min_scores": 1, "explore": 0})
    board = {"writing": {SONNET: {"n": 5, "score": 5.0, "low": 5.0, "cost": 0}}}
    assert routing.decide(scores.config, ask(WRITE), board=board).model == SONNET
    assert routing.decide(scores.config, chat, board=board).model == TERRA


def test_the_gate_refuses_a_model_that_cannot_take_the_request(make):
    cv = make(slots=SLOTS, capabilities={SONNET: {"images": False}})
    decision = cv.decide("auto", [*ask("Look.", IMAGE), *ask(WRITE)])
    decision.ladder = [SONNET, *decision.ladder]
    with pytest.raises(routing.GateRefused, match="does not take images"):
        routing.gate(cv.config, decision)


@WAYS
def test_when_nothing_can_take_it_the_vision_slot_is_tried_then_it_is_refused(make, fake, how):
    chat = [*ask("Look.", IMAGE), *ask("Prove this step by step.")]
    blind = {SONNET: {"images": False}, OPUS: {"images": False}}
    cv = make(slots={"balanced": [SONNET], "strong": [OPUS], "vision": [SOL]}, capabilities=blind)
    answer = through(cv, how, "auto", chat)
    assert answer.model == SOL and answer.decision["slot"] == "vision"
    fake.calls.clear()
    fake.relayed.clear()
    for name, slots in (("auto", {"balanced": [SONNET], "strong": [OPUS]}), ("crossvet/strong", {"strong": [OPUS], "vision": [SOL]})):
        with pytest.raises(routing.NoModelFits, match=re.escape(OPUS) + " does not take images"):
            through(make(slots=slots, capabilities=blind), how, name, chat)
    assert called(fake) == []


def test_a_request_too_long_for_the_slot_goes_to_the_long_slot(make):
    cv = make(slots={"balanced": [SONNET], "strong": [OPUS], "long": [SOL]}, capabilities={SONNET: {"context": 1500}, OPUS: {"context": 1500}})
    decision = cv.decide("auto", ask("Write an email. " + "x" * 4000))
    assert (decision.model, decision.slot) == (SOL, "long")


@WAYS
def test_a_private_request_is_refused_rather_than_sent_elsewhere(make, fake, how):
    cv = make(slots={**SLOTS, "vision": [SOL], "long": [SOL], "private": [GEMMA]}, capabilities={GEMMA: {"images": False}})
    with pytest.raises(routing.PrivateRequest, match="no model in the private slot can take it"):
        through(cv, how, "auto", ask("[private] what is this?", IMAGE))
    assert called(fake) == []
    assert through(cv, how, "auto", ask("[private] what is this?")).model == GEMMA


# --- the per-call cap ---

@WAYS
def test_a_model_over_the_cap_is_skipped_for_one_that_fits(make, fake, how):
    cv = make(slots={"strong": ["anthropic:claude-fable-5-2", LUNA]}, limits={"max_usd_per_call": 0.01})
    answer = through(cv, how, "crossvet/strong", ask(WRITE))
    assert answer.model == LUNA and called(fake) == [LUNA] and "per-call cap" in answer.decision["reason"]


@WAYS
def test_an_unpriced_model_is_not_moved_forward_by_the_cap(make, fake, how):
    cap = {"max_usd_per_call": 0.01}
    with pytest.raises(BudgetExceeded):
        through(make(slots={"strong": [OPUS, UNPRICED]}, limits=cap), how, "crossvet/strong", ask(WRITE))
    assert called(fake) == []
    assert through(make(slots={"strong": [OPUS, UNPRICED, LUNA]}, limits=cap), how, "crossvet/strong", ask(WRITE)).model == LUNA
    assert through(make(slots={"strong": [UNPRICED, OPUS]}, limits=cap), how, "crossvet/strong", ask(WRITE)).model == UNPRICED


@WAYS
def test_all_over_the_cap_is_refused_by_the_cap_as_before(make, fake, how):
    for orderer in (None, lambda ladder, task: ladder[::-1]):
        cv = make(slots={"strong": [OPUS, SOL, UNPRICED]}, limits={"max_usd_per_call": 0.0001})
        cv.orderer = orderer
        with pytest.raises(BudgetExceeded):
            through(cv, how, "crossvet/strong", ask(WRITE))
    cv = make(slots={"strong": [OPUS, LUNA]}, limits={"max_usd_per_call": 0.001}, capabilities={LUNA: {"images": False}})
    assert cv.decide("crossvet/strong", ask(WRITE, IMAGE)).ladder == [OPUS]
    with pytest.raises(BudgetExceeded):
        through(cv, how, "crossvet/strong", ask(WRITE, IMAGE))
    assert called(fake) == []


@pytest.mark.parametrize("how", ["ask", "grounded", "relay"])
def test_the_cap_is_counted_exactly_as_the_check_counts_it(make, monkeypatch, how):
    from crossvet import serpvet

    seen = []
    cv = make(slots={"strong": [OPUS]}, limits={"max_usd_per_call": 5})
    monkeypatch.setattr(cv.config, "cost", lambda model, tokens_in, tokens_out: seen.append((tokens_in, tokens_out)) or 0.0, raising=False)
    chat = [{"role": "system", "content": 'Say "hi"\n' * 50}, *ask(WRITE + "\n\"quoted\" é" * 50)]
    if how == "relay":
        cv.relay("crossvet/strong", {"messages": chat, "tools": TOOLS, "max_tokens": 77})
    else:
        source = serpvet.Source(n=1, title="t", url="https://example.com", text='"s"\n' * 500)
        cv.ask("crossvet/strong", chat, grounding=serpvet.Grounding(query="q", sources=[source]) if how == "grounded" else None)
    assert len(set(seen[:3])) == 1 and len(seen) >= 3  # the limits, the gate, then the check


def test_the_server_says_which_model_cannot_take_it(make):
    from starlette.testclient import TestClient

    cv = make(slots={"balanced": [SONNET]}, capabilities={SONNET: {"images": False}})
    reply = TestClient(server.create_app(cv, token="")).post("/v1/chat/completions", json={
        "model": "auto", "messages": [*ask("Look.", IMAGE), *ask(WRITE)]})
    assert reply.status_code == 400 and reply.json()["error"]["type"] == "no_model_fits"
    capped = make(slots={"balanced": [OPUS]}, limits={"max_usd_per_call": 0.0001})
    reply = TestClient(server.create_app(capped, token="")).post("/v1/chat/completions", json={"model": "auto", "messages": ask(WRITE)})
    assert reply.status_code == 429


# --- settings ---

@pytest.mark.parametrize(("facts", "says"), [
    ({LUNA: {"video": True}}, "may only hold"), ({LUNA: {"images": "no"}}, "images must be true or false"),
    ({LUNA: {"context": 0}}, "context must be"), ({LUNA: {"context": True}}, "context must be"), ({LUNA: 5}, "may only hold"),
    ({"luna": {"images": False}}, 'capabilities."luna"'), ({"acme:x": {"images": False}}, 'capabilities."acme:x"')])
def test_bad_capabilities_are_refused(facts, says):
    with pytest.raises(ValueError, match=re.escape(says) if "(" in says else says):
        parse({"capabilities": facts})


# --- resting a provider that just failed ---

def outage():
    from crossvet.providers import Outage

    return Outage("HTTP 503 from api: busy")


@WAYS
def test_a_failing_provider_goes_last_for_a_while(make, fake, how):
    cv = make(slots=SLOTS, router={"cooldown_seconds": 60})
    now = [1000.0]
    cv.clock = lambda: now[0]
    fake.on(SONNET, outage(), "fine")
    assert through(cv, how, "auto", ask(WRITE)).model == TERRA
    resting = cv.decide("auto", ask(WRITE))
    assert resting.ladder == [TERRA, SOL, SONNET]
    assert "anthropic failed a moment ago" in resting.reason
    now[0] += 61
    assert cv.decide("auto", ask(WRITE)).model == SONNET
    now[0] -= 61
    assert through(cv, how, "sonnet", ask(WRITE)).model == SONNET  # a model you name is still called
    assert cv.decide("auto", ask(WRITE)).model == SONNET           # and its answer ends the rest


def test_resting_is_off_by_default(make, fake):
    cv = make(slots=SLOTS)
    fake.on(SONNET, outage())
    cv.ask("auto", ask(WRITE))
    assert cv.resting == {} and cv.decide("auto", ask(WRITE)).model == SONNET


def test_what_does_not_start_or_end_a_rest(make, fake):
    from crossvet.providers import AccountError, ProviderError, Reply

    cv = make(slots=SLOTS, router={"cooldown_seconds": 60})
    fake.on(SONNET, ProviderError("HTTP 400 from api: bad request"), AccountError("HTTP 429 from api: insufficient_quota"))
    cv.ask("auto", ask(WRITE))
    assert cv.resting == {}
    cv.ask("auto", ask(WRITE))
    assert cv.resting == {} and cv.refused == {"anthropic"}
    cv = make(slots=SLOTS, router={"cooldown_seconds": 60})
    fake.script[SONNET] = [outage(), Reply(text="half an ans", model=SONNET, stop="error")]
    cv.ask("auto", ask(WRITE))
    cv.ask("sonnet", ask(WRITE))
    assert "anthropic" in cv.resting


def test_resting_only_reorders(make):
    cv = make(slots={"balanced": [SONNET], "strong": [OPUS], "private": [GEMMA]}, router={"cooldown_seconds": 60})
    cv.resting = {"anthropic": cv.clock() + 60, "ollama": cv.clock() + 60}
    assert cv.decide("auto", ask(WRITE)).ladder == [SONNET, OPUS]
    assert cv.decide("auto", ask("[private] hi")).ladder == [GEMMA]


def test_an_orderer_cannot_put_a_resting_provider_first(make):
    cv = make(slots={"strong": [LUNA, OPUS]}, router={"cooldown_seconds": 60})
    cv.orderer = lambda ladder, task: ladder[::-1]
    assert cv.decide("crossvet/strong", ask(WRITE)).ladder == [OPUS, LUNA]
    cv.resting = {"anthropic": cv.clock() + 60}
    assert cv.decide("crossvet/strong", ask(WRITE)).ladder == [LUNA, OPUS]


def test_resting_never_moves_a_model_of_unknown_cost_forward(make):
    cv = make(slots={"strong": [LUNA, UNPRICED, HAIKU]}, router={"cooldown_seconds": 60}, limits={"max_usd_per_call": 0.5})
    cv.resting = {"openai": cv.clock() + 60}
    assert cv.decide("crossvet/strong", ask(WRITE)).ladder == [LUNA, UNPRICED, HAIKU]
    cv.orderer = lambda ladder, task: [UNPRICED, HAIKU, LUNA]
    assert cv.decide("crossvet/strong", ask(WRITE)).ladder[0] == LUNA  # refused as a move, never GateRefused


# --- private patterns ---

def fake_tokens():
    return {"github": "gh" + "p_" + "a1B2" * 9, "github app": "gh" + "s_" + "Z9y8" * 9, "github fine": "github" + "_pat_" + "a1B2c3" * 8,
            "slack": "xo" + "xb-" + "1234567890-abcdefghij", "google": "AI" + "za" + "Sy0a_-" * 5 + "abcde"}


@pytest.mark.parametrize("name", list(fake_tokens()))
@WAYS
def test_vendor_tokens_are_private(make, fake, how, name):
    token = fake_tokens()[name]
    with pytest.raises(routing.PrivateRequest):
        through(make(slots=SLOTS), how, "auto", ask(f"Write a config that uses {token} please"))
    assert called(fake) == []
    assert routing.private_in([*ask("hi"), {"role": "tool", "content": '{\\"key\\":\\"' + token + '\\"}'}])
    assert routing.private_in([{"role": "system", "content": f"use {token}"}, *ask("hi")])


def test_attorney_client_is_a_private_phrase_like_confidential():
    for phrase in ("This is an attorney-client memo", "ATTORNEY CLIENT privileged"):
        assert routing.private_in(ask(phrase)) and not routing.private_in([{"role": "system", "content": phrase}, *ask("hi")])


@pytest.mark.parametrize("text", ["how do ghp_ tokens work", "the xoxb- prefix", "what does an attorney do for a client",
                                  "rename ghost_writer_name to github_path_name", "gho_st", "AIza is a prefix"])
def test_ordinary_text_about_tokens_is_not_private(text):
    assert not routing.private_in(ask(text))
