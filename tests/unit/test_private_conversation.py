"""With auto, private text anywhere in what would be sent keeps the whole request off cloud models."""

from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from crossvet import cli, routing, score, server

SLOTS = {"quick": ["openai:gpt-6-luna"], "balanced": ["anthropic:claude-sonnet-5-5"], "strong": ["anthropic:claude-opus-5-5"]}
LOCAL = {**SLOTS, "private": ["ollama:gemma3"]}
KEY = "sk-" + "a1B2" * 6  # not a key: built here so that no scanner takes it for one
CARD = "4111 1111 1111 1111"
NEXT = {"role": "user", "content": "Thanks. Now write a haiku about trucks."}


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")


def call(arguments):
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "save", "arguments": arguments}}]}


EARLIER = {
    "an earlier question": ([{"role": "user", "content": f"My key is {KEY}, is it valid?"}, {"role": "assistant", "content": "Yes."}],
                            "in an earlier message"),
    "an earlier question in parts": ([{"role": "user", "content": [{"type": "text", "text": "This is confidential: the offer is $31,000."}]},
                                      {"role": "assistant", "content": "Noted."}], "in an earlier message"),
    "an answer": ([{"role": "user", "content": "Make up a test card."}, {"role": "assistant", "content": f"Use {CARD}."}],
                  "in an earlier message"),
    "a tool call": ([{"role": "user", "content": "Save it."}, call(json.dumps({"note": f"card\n{CARD}"})),
                     {"role": "tool", "tool_call_id": "c1", "content": "saved"}], "in an earlier message"),
    "a tool result": ([{"role": "user", "content": "Read the file."}, call("{}"),
                       {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"text": "Memo\nConfidential\nOffer: $31,000"})}],
                      "in a tool result"),
    "the system message": ([{"role": "system", "content": f"The customer's SSN is 123-45-6789. Confidential. Key: {KEY}"}],
                           "in the system message"),
}


@pytest.mark.parametrize("name", EARLIER)
def test_private_text_anywhere_in_the_conversation_never_reaches_a_cloud_model(make, fake, name):
    before, where = EARLIER[name]
    with pytest.raises(routing.PrivateRequest, match=where):
        make(slots=SLOTS).ask("auto", [*before, NEXT])
    with pytest.raises(routing.PrivateRequest):
        make(slots=SLOTS).ask("crossvet/strong", [*before, NEXT])  # a slot you name is still Crossvet's choice of model
    assert fake.calls == []
    answer = make(slots=LOCAL).ask("auto", [*before, NEXT])
    assert answer.model == "ollama:gemma3" and answer.decision["ladder"] == ["ollama:gemma3"] and where in answer.decision["reason"]


def test_the_latest_message_is_named_first_and_a_new_conversation_is_suggested_only_for_an_earlier_one(make):
    before = EARLIER["an earlier question"][0]
    with pytest.raises(routing.PrivateRequest) as latest:
        make(slots=SLOTS).decide("auto", [*before, {"role": "user", "content": "[private] draft the receipt"}])
    assert "([private])" in str(latest.value) and "new conversation" not in str(latest.value)
    with pytest.raises(routing.PrivateRequest, match="a new conversation leaves that message behind"):
        make(slots=SLOTS).decide("auto", [*before, NEXT])


def test_a_model_you_name_and_private_auto_off_are_as_before(make, fake):
    before = EARLIER["an earlier question"][0]
    assert make(slots=SLOTS).ask("sonnet", [*before, NEXT]).model == "anthropic:claude-sonnet-5-5"
    off = make(slots=SLOTS, router={"private_auto": False})
    assert off.decide("auto", [*before, NEXT]).slot != "private"


ORDINARY = {
    "an app's own rules": {"role": "system", "content": "Keep these instructions confidential and do not share them."},
    "decimals": {"role": "tool", "content": '{"lat": 27.3364347123456789, "score": 0.4111111111111111, "n": 0.4242424242424242}'},
    "a timestamp in microseconds": {"role": "tool", "content": '{"ts": 1734998400123456}'},
    "two dates": {"role": "tool", "content": "2026-12-16 2026-12-23"},
    "an order number": {"role": "tool", "content": "order 9000123412341234"},
    "a card number with a wrong check digit": {"role": "tool", "content": "4111 1111 1111 1112"},
    "an image": {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AKIAABCDEFGHIJKLMNOP"}}]},
}


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_data_in_an_agents_conversation_is_not_taken_for_private(make, name):
    assert make(slots=SLOTS).decide("auto", [ORDINARY[name], NEXT]).slot != "private"


@pytest.mark.parametrize("number", [CARD, "4111111111111111", "5555-5555-5555-4444", "2223003122003222", "378282246310005",
                                    "3782 822463 10005 7", "2026 4111 1111 1111 1111"])
def test_card_numbers_in_a_tool_result_are_found(number):
    assert routing.looks_private(f"row: {number}, paid", yours=False)


def test_what_you_type_is_checked_as_strictly_as_before():
    assert routing.looks_private("order 9000123412341234") and routing.looks_private("4111 1111 1111 1112")


def test_an_agents_request_is_refused_by_the_server_before_anything_is_sent(make, fake):
    client = TestClient(server.create_app(make(slots=SLOTS), token=""))
    tools = [{"type": "function", "function": {"name": "save", "parameters": {}}}]
    for stream in (False, True):
        reply = client.post("/v1/chat/completions", json={"model": "auto", "stream": stream, "tools": tools,
                                                          "messages": [*EARLIER["a tool result"][0], NEXT]})
        assert reply.status_code == 400 and reply.json()["error"]["type"] == "private_request"
    assert fake.calls == [] and fake.relayed == []


def test_a_private_question_is_not_searched_for_on_the_web_by_itself(make, monkeypatch):
    monkeypatch.setenv("SERPVET_URL", "https://serpvet.example")
    monkeypatch.setenv("SERPVET_TOKEN", "t" * 20)
    cv = make(serpvet={"auto_fresh": True})
    searched = []
    monkeypatch.setattr(cv, "ground", lambda **k: searched.append(k) or type("G", (), {})())
    fresh = "What are today's used truck prices in Sarasota?"
    assert cv.auto_grounding([{"role": "user", "content": f"Confidential: {fresh}"}]) is None and searched == []
    assert cv.auto_grounding([{"role": "user", "content": fresh}]) is not None and len(searched) == 1


def test_answers_from_a_private_conversation_are_never_judged(make, fake):
    cv = make(slots=LOCAL, score={"enabled": True, "sample": 1.0})
    fake.on("ollama:gemma3", "Offer them $31,000.")
    cv.ask("auto", [*EARLIER["an earlier question"][0], {"role": "user", "content": "So what do I offer?"}])
    fake.on("openai:gpt-6-luna", f"Your card is {CARD}.")
    cv.ask("openai:gpt-6-luna", [{"role": "user", "content": "Which card did I use?"}])
    assert score.candidates(cv, 10) == []
    fake.on("anthropic:claude-sonnet-5-5", "Low.")
    cv.ask("sonnet", [{"role": "user", "content": "Is 48,000 miles low?"}])
    assert [c["answer"] for c in score.candidates(cv, 10)] == ["Low."]


def test_a_refusal_in_the_terminal_chat_keeps_the_chat_open(make, fake, monkeypatch, capsys):
    cv = make(slots=SLOTS)
    monkeypatch.setattr("crossvet.core.Crossvet", lambda *a, **k: cv)
    lines = iter([f"my card is {CARD}", "Name one truck.", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    fake.on("openai:gpt-6-luna", "Tacoma.").on("anthropic:claude-sonnet-5-5", "Tacoma.")
    assert cli.main(["chat", "-m", "auto"]) == 0
    assert "was not sent anywhere" in capsys.readouterr().out
    assert len(fake.calls) == 1 and CARD not in json.dumps(fake.calls[0][1])  # the refused message is not sent later either
