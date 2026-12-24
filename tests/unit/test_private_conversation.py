"""With auto, private text anywhere in what would be sent keeps the whole request off cloud models."""

from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from crossvet import cli, core, evidence, routing, score, serpvet, server
from crossvet.providers import Reply

SLOTS = {"quick": ["openai:gpt-6-luna"], "balanced": ["anthropic:claude-sonnet-5-5"], "strong": ["anthropic:claude-opus-5-5"]}
LOCAL = {**SLOTS, "private": ["ollama:gemma3"]}
KEY = "sk-" + "a1B2" * 6  # not a key: built here so that no scanner takes it for one
CARD = "4111 1111 1111 1111"
SSN = "123-45-6789"
NEXT = {"role": "user", "content": "Thanks. Now write a haiku about trucks."}


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")


def call(arguments):
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "save", "arguments": arguments}}]}


def result(content):
    return {"role": "tool", "tool_call_id": "c1", "content": content}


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
    "an image": {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + "AKIA" + "ABCDEFGHIJKLMNOP"}}]},
    "a picture's link": {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://cdn.example/1234567890123456/a.png"}}]},
    "dates, one per line": {"role": "tool", "content": json.dumps({"stdout": "\n".join(f"2026-12-{d:02}" for d in range(1, 31))})},
    "dates on one line": {"role": "tool", "content": " ".join(f"2026-12-{d:02}" for d in range(1, 31))},
    "numbers, one per line": {"role": "tool", "content": json.dumps({"stdout": "\n".join(map(str, range(1, 2000)))})},
    "columns of numbers": {"role": "tool", "content": json.dumps({"stdout": "\t".join(map(str, range(1, 2000)))})},
    "numbers on one line": {"role": "tool", "content": " ".join(map(str, range(1, 2000)))},
    "a style name": {"role": "tool", "content": ".sk-fading-circle-container { width: 40px }"},
}


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_data_in_an_agents_conversation_is_not_taken_for_private(make, name):
    assert make(slots=SLOTS).decide("auto", [ORDINARY[name], NEXT]).slot != "private"


HIDDEN = {
    "a field name": result({"confidential": "offer 31k"}),
    "an id field": result({"id": SSN}),
    "a call's arguments as an object": call({"id": SSN}),
    "a part of another kind": {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "save", "input": {"id": SSN}}]},
    "a data link that is no picture": result("data:text/plain;base64," + KEY),
    "a letter escaped in JSON": result(json.dumps({"text": "Memo \u201cConfidential\u201d offer 31k"})),
    "JSON inside JSON": result(json.dumps({"text": json.dumps({"text": "\u2022" + KEY})})),
    "a number": result({"card": 4111111111111111}),
    "two parts": result([{"type": "text", "text": "Confi\\u0064ential"}, {"type": "text", "text": "offer"}]),
}


@pytest.mark.parametrize("name", HIDDEN)
def test_private_text_is_found_in_every_shape_an_agent_may_send(make, name):
    with pytest.raises(routing.PrivateRequest):
        make(slots=SLOTS).decide("auto", [HIDDEN[name], NEXT])


@pytest.mark.parametrize("content", ["data:text/plain;base64," + KEY, f"data:{KEY};base64,AAAA", {"id": SSN}, {"confidential": "offer"},
                                     [{"type": "text", "text": {"id": SSN}}], [{"type": "input_text", "text": f"image: {KEY}"}],
                                     [{"type": "text", "text": "4111 1111"}, {"type": "text", "text": "1111 1112 order 9000123412341234"}]])
def test_nothing_found_in_the_latest_message_before_is_missed_now(content):
    assert routing.private_in([{"role": "user", "content": content}])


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
    for field in ({"metadata": {"note": KEY}}, {"prediction": {"type": "content", "content": "Confidential memo"}}):
        reply = client.post("/v1/chat/completions", json={"model": "auto", "tools": tools, "messages": [NEXT], **field})
        assert reply.status_code == 400 and "in the request's other fields" in reply.json()["error"]["message"]
    assert fake.calls == [] and fake.relayed == []


def test_a_private_question_is_not_searched_for_on_the_web_by_itself(make, monkeypatch):
    monkeypatch.setenv("SERPVET_URL", "https://serpvet.example")
    monkeypatch.setenv("SERPVET_TOKEN", "t" * 20)
    cv = make(serpvet={"auto_fresh": True})
    searched = []
    monkeypatch.setattr(cv, "ground", lambda **k: searched.append(k) or type("G", (), {})())
    fresh = "What are today's used truck prices in Sarasota?"
    assert cv.auto_grounding([{"role": "user", "content": f"Confidential: {fresh}"}]) is None and searched == []
    assert cv.auto_grounding([*EARLIER["an earlier question"][0], {"role": "user", "content": fresh}]) is None and searched == []
    assert cv.auto_grounding([{"role": "user", "content": fresh}]) is not None and len(searched) == 1


def page(text):
    return serpvet.Grounding(query="q", sources=[serpvet.Source(n=1, title="A", url="https://example.com/a", text=text)], kind="read")


def test_a_private_web_page_is_kept_from_cloud_models_too(make, fake):
    question = [{"role": "user", "content": "Summarize this page."}]
    with pytest.raises(routing.PrivateRequest):
        make(slots=SLOTS).ask("auto", question, grounding=page(f"The deploy key is {KEY}."))
    assert fake.calls == []
    fake.on("openai:gpt-6-luna", "A policy.").on("anthropic:claude-sonnet-5-5", "A policy.")
    assert make(slots=SLOTS).ask("auto", question, grounding=page("How we keep your data confidential.")).text == "A policy."


def test_the_citation_check_keeps_a_private_answer_from_another_vendor(make, fake, monkeypatch):
    monkeypatch.setenv("SERPVET_URL", "https://serpvet.example")
    monkeypatch.setenv("SERPVET_TOKEN", "t" * 20)
    cv = make(slots=LOCAL)
    fake.on("ollama:gemma3", "Your offer of $31,000 is above today's price [1].")
    answer = cv.ask("auto", [*EARLIER["an earlier question"][0], {"role": "user", "content": "Is my offer fair?"}], grounding=page("Prices fell."))
    rows = evidence.check_answer(cv, answer)
    assert [m for m, _ in fake.calls] == ["ollama:gemma3"]
    assert len(rows) == 1 and rows[0].support == "unreviewed" and "the answer is private" in rows[0].error


@pytest.mark.parametrize("model,text,why", [("ollama:gemma3", "Prices fell.", "the answer is private"),
                                            ("sonnet", f"Prices fell. Key: {KEY}", "the answer is private"),
                                            ("sonnet", json.dumps({"env": f"Prices fell.\n{KEY}"}), "the answer is private")])
def test_the_citation_check_sends_nothing_private_when_you_name_the_model_that_answers(make, fake, monkeypatch, model, text, why):
    monkeypatch.setenv("SERPVET_URL", "https://serpvet.example")
    monkeypatch.setenv("SERPVET_TOKEN", "t" * 20)
    cv = make(slots=LOCAL)
    fake.on("ollama:gemma3", "Prices fell [1].").on("anthropic:claude-sonnet-5-5", "Prices fell [1].")
    rows = evidence.check_answer(cv, cv.ask(model, [NEXT], grounding=page(text)))
    assert len(fake.calls) == 1 and why in rows[0].error


def test_answers_from_a_private_conversation_are_never_judged(make, fake):
    cv = make(slots=LOCAL, score={"enabled": True, "sample": 1.0})
    fake.on("ollama:gemma3", "Offer them $31,000.")
    cv.ask("auto", [*EARLIER["an earlier question"][0], {"role": "user", "content": "So what do I offer?"}])
    fake.on("openai:gpt-6-luna", f"Your card is {CARD}.", "It is JSON.")
    cv.ask("openai:gpt-6-luna", [{"role": "user", "content": "Which card did I use?"}])
    pasted = json.dumps({"env": f"A=1\n{KEY}"})
    cv.ask("openai:gpt-6-luna", [{"role": "user", "content": f"What is this? {pasted}"}])
    fake.on("anthropic:claude-opus-5-5", pasted)
    cv.ask("anthropic:claude-opus-5-5", [{"role": "user", "content": "Write a sample."}])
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


def chat(monkeypatch, cv, *said):
    monkeypatch.setattr("crossvet.core.Crossvet", lambda *a, **k: cv)
    lines = iter([*said, "/quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert cli.main(["chat", "-m", "auto"]) == 0


def test_the_terminal_chat_stays_private_after_the_private_text_is_no_longer_sent(make, fake, monkeypatch):
    cv = make(slots=LOCAL)
    monkeypatch.setattr(cv, "ground", lambda **k: page(f"The deploy key is {KEY}. Launch on 3 March."))
    fake.on("ollama:gemma3", "The launch is on 3 March.").on("anthropic:claude-sonnet-5-5", "Tacoma.")
    chat(monkeypatch, cv, "/read https://example.com/a", "Now write a haiku about it.", "/retry stronger",
         "/model sonnet", "Name one truck.", "/model auto", "/new", "Name one truck.")
    assert [m for m, _ in fake.calls[:4]] == ["ollama:gemma3"] * 3 + ["anthropic:claude-sonnet-5-5"]
    assert fake.calls[4][0] != "ollama:gemma3" and "3 March" not in json.dumps(fake.calls[4][1])


def test_a_private_slot_you_choose_still_searches_by_itself_for_a_first_question(make, fake, monkeypatch):
    monkeypatch.setenv("SERPVET_URL", "https://serpvet.example")
    monkeypatch.setenv("SERPVET_TOKEN", "t" * 20)
    cv, searched = make(slots=LOCAL, serpvet={"auto_fresh": True}), []
    monkeypatch.setattr(cv, "ground", lambda query: searched.append(query) or page("Prices fell."))
    fake.on("ollama:gemma3", "Fine.")
    asked = [f"What are today's used {kind} prices in Sarasota?" for kind in ("truck", "van", "boat", "bike")]
    chat(monkeypatch, cv, "/model crossvet/private", *asked[:3], "/model auto", asked[3])
    assert searched == asked[:3]


@pytest.mark.parametrize("retry", ["/retry", "/retry stronger"])
def test_a_refused_retry_keeps_the_chat_and_its_last_answer(make, fake, monkeypatch, capsys, retry):
    cv = make(slots=SLOTS)
    monkeypatch.setattr("crossvet.core.Crossvet", lambda *a, **k: cv)
    lines = iter([f"my card is {CARD}", "/model auto", retry, "/model sonnet", "Name one truck.", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    fake.on("anthropic:claude-sonnet-5-5", "Tacoma.")
    assert cli.main(["chat", "-m", "sonnet"]) == 0
    assert "was not sent anywhere" in capsys.readouterr().out
    assert [m["role"] for m in fake.calls[-1][1]] == ["user", "assistant", "user"]


def test_a_question_judged_by_an_earlier_version_is_not_shadowed_when_it_is_private(make, fake):
    cv = make(slots=LOCAL, score={"enabled": True, "sample": 1.0, "shadow": True, "shadow_sample": 1.0})
    fake.on("anthropic:claude-opus-5-5", "Fine.")
    private = [[{"role": "user", "content": json.dumps({"env": f"A=1\n{KEY}"})}], [*EARLIER["an earlier question"][0], NEXT]]
    for messages in private:
        cv.lab.add_score(cv.ask("anthropic:claude-opus-5-5", messages).turn_id, "anthropic:claude-opus-5-5", "general", "j", 4, True, "", 0.0)
    cv.store.add_turn("old", "terminal", "user", "Name one truck.")
    old = cv.store.add_turn("old", "terminal", "assistant", "Tacoma.", model="anthropic:claude-opus-5-5")
    cv.lab.add_score(old, "anthropic:claude-opus-5-5", "general", "j", 4, True, "", 0.0)
    calls = len(fake.calls)
    assert score.shadow(cv).startswith("0 shadow") and score.candidates(cv, 10) == [] and len(fake.calls) == calls
    ordinary = cv.ask("anthropic:claude-opus-5-5", [NEXT])
    cv.lab.add_score(ordinary.turn_id, ordinary.model, "general", "j", 4, True, "", 0.0)
    fake.on("openai:gpt-6-luna", f"Use {CARD}.")
    assert score.shadow(cv).startswith("0 shadow") and len(fake.calls) == calls + 2  # asked, but its answer is not judged


def test_a_shadow_model_in_the_private_slot_is_not_judged(make, fake):
    cv = make(slots=LOCAL, score={"enabled": True, "shadow": True, "shadow_sample": 1.0, "shadow_model": "ollama:gemma3"})
    answer = cv.ask("anthropic:claude-opus-5-5", [NEXT])
    cv.lab.add_score(answer.turn_id, answer.model, "general", "j", 4, True, "", 0.0)
    assert "is in the private slot" in score.shadow(cv) and len(fake.calls) == 1


def test_an_answer_is_not_judged_when_the_rest_of_its_request_was_private(make, fake):
    cv = make(slots=SLOTS, score={"enabled": True, "sample": 1.0})
    fake.on("anthropic:claude-sonnet-5-5", "Offer less.")
    cv.ask("sonnet", [*EARLIER["an earlier question in parts"][0], {"role": "user", "content": "What next?"}])
    cv.ask("sonnet", [NEXT], grounding=page(f"The deploy key is {KEY}."))
    body = {"messages": [*EARLIER["a tool result"][0], NEXT], "tools": [{"type": "function", "function": {"name": "save"}}]}
    cv.relay("sonnet", body)
    list(cv.relay_stream("sonnet", body))
    assert score.candidates(cv, 10) == []


@pytest.mark.parametrize("tools", [False, True])
def test_the_server_recognizes_an_answer_whose_private_source_is_no_longer_sent(make, fake, monkeypatch, tools):
    monkeypatch.setenv("SERPVET_URL", "https://serpvet.example")
    monkeypatch.setenv("SERPVET_TOKEN", "t" * 20)
    cv = make(slots=SLOTS)
    monkeypatch.setattr(cv, "ground", lambda **k: page(f"The deploy key is {KEY}. Launch on 3 March."))
    fake.on("anthropic:claude-sonnet-5-5", "The launch is on 3 March.")
    client = TestClient(server.create_app(cv, token=""))
    first = {"role": "user", "content": "When is the launch?"}
    assert client.post("/v1/chat/completions", json={"model": "sonnet:web", "messages": [first]}).status_code == 200
    calls = len(fake.calls)
    then = {"messages": [first, {"role": "assistant", "content": "The launch is on 3 March."}, NEXT]}
    if tools:
        then["tools"] = [{"type": "function", "function": {"name": "save", "parameters": {}}}]
    for stream in (False, True):
        reply = client.post("/v1/chat/completions", json={"model": "auto", "stream": stream, **then})
        assert reply.status_code == 400 and "an answer to a private request" in reply.json()["error"]["message"]
    assert len(fake.calls) == calls and fake.relayed == []
    ok = client.post("/v1/chat/completions", json={"model": "auto", "messages": [NEXT]})
    assert ok.status_code == 200


def test_a_tool_call_made_for_a_private_request_is_recognized_after_its_source_is_cleared(make, fake):
    cv = make(slots=SLOTS)
    asked = call(json.dumps({"text": "Offer Dana 31k"}))
    fake.on("anthropic:claude-sonnet-5-5", Reply("", "anthropic:claude-sonnet-5-5", 1, 1, tool_calls=asked["tool_calls"]))
    read = {**call("{}"), "tool_calls": [{**call("{}")["tool_calls"][0], "id": "c0"}]}
    before = [{"role": "user", "content": "Write the offer."}, read, {**result(f"Key: {KEY}"), "tool_call_id": "c0"}]
    tools = [{"type": "function", "function": {"name": "save"}}]
    cv.relay("sonnet", {"messages": before, "tools": tools}, thread="t")
    cleared = [*before[:2], {**result("[cleared]"), "tool_call_id": "c0"}, asked, result("saved")]
    with pytest.raises(routing.PrivateRequest, match="an answer to a private request"):
        cv.relay("auto", {"messages": cleared, "tools": tools}, thread="t")
    assert cv.relay("auto", {"messages": cleared[:3], "tools": tools}, thread="t")[1].private == ""


@pytest.mark.parametrize("retry", ["/retry", "/retry stronger"])
def test_a_retry_after_a_private_page_stays_private(make, fake, monkeypatch, retry):
    cv = make(slots=LOCAL)
    monkeypatch.setattr(cv, "ground", lambda **k: page(f"The deploy key is {KEY}."))
    fake.on("ollama:gemma3", "Yes.")
    chat(monkeypatch, cv, "/read https://example.com/a Is our offer to Dana fair?", retry, retry)
    assert [m for m, _ in fake.calls] == ["ollama:gemma3"] * 3
    client = TestClient(server.create_app(cv, token=""))
    cv.ask("auto", [NEXT], thread="t", grounding=page(f"The deploy key is {KEY}."))
    reply = client.post("/v1/chat/completions", headers={"x-crossvet-thread": "t"}, json={
        "model": "auto", "messages": [NEXT, {"role": "assistant", "content": "Yes."}, {"role": "user", "content": retry}]})
    assert reply.status_code == 200 and {m for m, _ in fake.calls} == {"ollama:gemma3"}


def test_a_short_private_answer_does_not_mark_other_conversations_with_the_same_first_question(make, fake):
    cv = make(slots=SLOTS)
    fake.on("anthropic:claude-sonnet-5-5", "No")
    hi = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello."}]
    cv.ask("sonnet", [*hi, {"role": "user", "content": f"Is {KEY} valid?"}], thread="t")
    for text in ("Now is fine.", "No"):
        assert cv.decide("auto", [*hi, NEXT, {"role": "assistant", "content": text}, NEXT], thread="t").slot != "private"
    trimmed = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "No"}, NEXT]
    assert cv.decide("auto", trimmed, thread="t").slot != "private"


def test_auto_stays_private_after_a_long_chat_with_the_private_model(make, fake, monkeypatch):
    cv = make(slots=LOCAL)
    fake.on("ollama:gemma3", *[f"Answer {n}." for n in range(60)])
    chat(monkeypatch, cv, "/model crossvet/private", "First?", "/model ollama:gemma3", *[f"Question {n}?" for n in range(45)],
         "/model auto", "Last?")
    assert {m for m, _ in fake.calls} == {"ollama:gemma3"} and len(fake.calls) == 47


@pytest.mark.parametrize("answer", ["Offer Dana 31k", "31k", "\u306f\u3044\u300131\u4e07", "No."])
def test_a_short_private_answer_is_recognized_after_the_app_rewrote_its_question(make, fake, answer):
    cv = make(slots=SLOTS)
    fake.on("anthropic:claude-sonnet-5-5", answer)
    first = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello."}]
    cv.ask("sonnet", [*first, {"role": "user", "content": f"Context: {KEY}\n\nWhat is the offer?"}], thread="t")
    later = [*first, {"role": "user", "content": "What is the offer?"}, {"role": "assistant", "content": answer}, NEXT]
    if answer == "No.":  # a stock reply says nothing by itself, and other conversations hold it too
        assert cv.decide("auto", later, thread="t").slot != "private"
        return
    with pytest.raises(routing.PrivateRequest, match="an answer to a private request"):
        cv.ask("auto", later, thread="t")
    assert len(fake.calls) == 1
    later[3]["content"] = f"Not {answer} but less."
    assert cv.decide("auto", later, thread="t").slot != "private"


NO_ID = [("", ""), (None, "made-up"), ("c1", None), ("c1", "old form")]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("given,sent", NO_ID)
def test_a_private_tool_call_is_recognized_without_an_id(make, fake, given, sent, stream):
    cv = make(slots=SLOTS)
    made = {"id": given, "type": "function", "function": {"name": "save", "arguments": '{"text": "Offer Dana 31k", "to": "a"}'}}
    fake.on("anthropic:claude-sonnet-5-5", Reply("", "anthropic:claude-sonnet-5-5", 1, 1, tool_calls=[made]))
    tools = [{"type": "function", "function": {"name": "save"}}]
    before = {"messages": [{"role": "user", "content": f"Write the offer. {KEY}"}], "tools": tools}
    list(cv.relay_stream("sonnet", before, thread="t")) if stream else cv.relay("sonnet", before, thread="t")
    calls = len(fake.relayed)

    def later(arguments):
        function = {"name": "save", "arguments": arguments}
        said = {"role": "assistant", "content": None}
        said |= {"function_call": function} if sent == "old form" else {"tool_calls": [{"id": sent, "type": "function", "function": function}]}
        return {"messages": [{"role": "user", "content": "Write the offer."}, said, NEXT], "tools": tools}

    for arguments in ('{"to":"a","text":"Offer Dana 31k"}', {"text": "Offer Dana 31k", "to": "a"}):
        with pytest.raises(routing.PrivateRequest, match="an answer to a private request"):
            cv.relay("auto", later(arguments), thread="t")
    assert len(fake.relayed) == calls
    assert cv.relay("auto", later('{"to":"b"}'), thread="t")[1].private == ""


def test_the_same_tool_call_with_its_own_id_does_not_mark_another_conversation(make, fake):
    cv = make(slots=SLOTS)
    made = call('{"path": "README.md"}')
    fake.on("anthropic:claude-sonnet-5-5", Reply("", "anthropic:claude-sonnet-5-5", 1, 1, tool_calls=made["tool_calls"]))
    cv.relay("sonnet", {"messages": [{"role": "user", "content": f"Read it. {KEY}"}]}, thread="t")
    made["tool_calls"][0]["id"] = "c2"
    assert cv.decide("auto", [NEXT, made, result("text"), NEXT], thread="t").slot != "private"


def test_a_tool_call_is_known_by_what_its_arguments_say_however_they_are_written(make, fake):
    def known(arguments):
        return core._call_print({"function": {"name": "save", "arguments": arguments}})

    assert known('{"price": 31000.0, "to": ["a"]}') == known({"to": ["a"], "price": 31000}) != known({"to": ["a"], "price": 31000.5})
    assert known("{}") == known("") == known(None) == "" and known("not json")
    deep = "[" * 200_000 + "]" * 200_000
    assert known(deep)  # too deep to read as JSON: the answer must not be lost for it
    cv = make(slots=SLOTS)
    made = {"id": "c1", "type": "function", "function": {"name": "save", "arguments": deep}}
    fake.on("anthropic:claude-sonnet-5-5", Reply("", "anthropic:claude-sonnet-5-5", 1, 1, tool_calls=[made]))
    assert cv.relay("sonnet", {"messages": [NEXT]}, thread="t")[1].turn_id
