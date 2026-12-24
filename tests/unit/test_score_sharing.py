"""What scoring, shadow answers and automatic web search send to others, and what they must leave out or not pay for twice."""

from __future__ import annotations

import time

import pytest
from starlette.testclient import TestClient

from crossvet import care, evidence, multi, score, serpvet, server, tuning
from crossvet.providers import AccountError, ProviderError, Reply

SLOTS = {"quick": ["openai:gpt-6-luna"], "balanced": ["anthropic:claude-sonnet-5-5"], "strong": ["anthropic:claude-opus-5-5"],
         "private": ["ollama:gemma3"]}
ON = {"enabled": True, "sample": 1.0, "shadow": True, "shadow_sample": 1.0}
KEY = "sk-" + "a1B2" * 6  # not a key: built here so that no scanner takes it for one
FRESH = {"role": "user", "content": "What are today's used truck prices in Sarasota?"}
TOOLS = [{"type": "function", "function": {"name": "save", "parameters": {}}}]
VERDICT = '{"score": 5, "correct": true, "why": "fine"}'


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    for name, value in {"OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": "x", "SERPVET_URL": "https://serpvet.example", "SERPVET_TOKEN": "t" * 20}.items():
        monkeypatch.setenv(name, value)


def asks(text):
    return {"role": "user", "content": text}


def judged(cv, model="anthropic:claude-opus-5-5", text="Name one truck."):
    answer = cv.ask(model, [asks(text)])
    cv.lab.add_score(answer.turn_id, model, "quick", "j", 4, True, "", 0.0)
    return answer


@pytest.mark.parametrize("field", [{"metadata": {"note": KEY}}, {"user": "123-45-6789"}])
@pytest.mark.parametrize("tools", [{"tools": TOOLS}, {}])
@pytest.mark.parametrize("model", ["auto", "sonnet"])
def test_a_request_with_a_private_field_is_not_searched_for_by_itself(make, monkeypatch, field, tools, model):
    cv, searched = make(slots=SLOTS, serpvet={"auto_fresh": True}), []
    page = serpvet.Grounding(query="q", sources=[serpvet.Source(n=1, title="A", url="https://example.com/a", text="Prices fell.")])
    monkeypatch.setattr(cv, "ground", lambda query: searched.append(query) or page)
    client = TestClient(server.create_app(cv, token=""))
    assert client.post("/v1/chat/completions", json={"model": model, "messages": [FRESH], **tools, **field}).status_code == 200
    assert searched == []
    assert client.post("/v1/chat/completions", json={"model": model, "messages": [FRESH], **tools, "user": "joe"}).status_code == 200
    assert searched == [FRESH["content"]]


@pytest.mark.parametrize("relay", [False, True])
def test_an_answer_given_one_from_a_private_model_you_named_is_not_judged(make, fake, relay):
    cv = make(slots=SLOTS, score=ON)
    fake.on("ollama:gemma3", "Offer Dana less than the last time.")
    first = asks("What now?")
    cv.ask("ollama:gemma3", [first], thread="t")
    then = [first, {"role": "assistant", "content": "Offer Dana less than the last time."}, asks("And then?")]
    if relay:
        cv.relay("sonnet", {"messages": then, "tools": TOOLS}, thread="t")
        list(cv.relay_stream("sonnet", {"messages": then, "tools": TOOLS}, thread="t"))
    else:
        cv.ask("sonnet", then, thread="t")
    assert score.candidates(cv, 10) == []
    assert cv.decide("auto", then, thread="t").slot != "private"  # auto is as before
    cv.ask("sonnet", [asks("Name one truck.")], thread="t")
    assert len(score.candidates(cv, 10)) == 1


def test_a_model_that_auto_chose_and_that_is_also_in_the_private_slot_does_not_stop_later_scores(make, fake):
    cv = make(slots={**SLOTS, "quick": ["ollama:gemma3"]}, score=ON)
    fake.on("ollama:gemma3", "The Toyota Tacoma is one.")
    first = asks("What is a truck?")
    assert cv.ask("crossvet/quick", [first], thread="t").model == "ollama:gemma3"
    cv.ask("sonnet", [first, {"role": "assistant", "content": "The Toyota Tacoma is one."}, asks("And another?")], thread="t")
    assert [c["question"] for c in score.candidates(cv, 10)] == ["And another?"]


def test_an_answer_whose_citations_were_checked_is_still_judged_and_the_check_itself_is_not(make, fake, monkeypatch):
    cv = make(slots=SLOTS, score=ON)
    page = serpvet.Grounding(query="u", sources=[serpvet.Source(n=1, title="A", url="https://example.com/a", text="Prices fell.")], kind="read")
    fake.on("anthropic:claude-sonnet-5-5", "Prices fell [1].").on("openai:gpt-6-luna", '{"verdict": "supported", "quote": "Prices fell."}')
    answer = cv.ask("sonnet", [asks("Did prices fall?")], grounding=page)
    assert evidence.check_answer(cv, answer)[0].support == "supported"
    assert score.shadow(cv).startswith("0 shadow")  # a citation score is not a judge's score to compare with
    assert [c["turn"] for c in score.candidates(cv, 10)] == [answer.turn_id]
    assert [q["turn"] for q in multi.past_questions(cv, 10)] == [answer.turn_id]
    cv.lab.rate(answer.turn_id, 1, "", source="chat")
    assert score.calibration(cv)["overall"]["n"] == 0
    fake.on("anthropic:claude-opus-5-5", "no").on("openai:gpt-6.1-sol", VERDICT.replace("5", "3"))
    assert score.run(cv, force_all=True).startswith("Judged 1")
    assert {k: {m: (c["n"], c["score"]) for m, c in v.items()} for k, v in score.leaderboard(cv).items()} == {"quick": {answer.model: (1, 4.0)}}
    assert care.weekly(cv, time.time() + 1)["judged_score"] == 4.0
    assert evidence.CITATION_JUDGE + "%" == score.CITATIONS


def test_a_reply_that_is_only_tool_calls_is_not_judged_as_an_answer(make, fake):
    cv = make(slots=SLOTS, score=ON)
    call = {"id": "c1", "type": "function", "function": {"name": "save", "arguments": "{}"}}
    fake.on("anthropic:claude-sonnet-5-5", Reply("", "anthropic:claude-sonnet-5-5", 1, 1, tool_calls=[call]), "Saved.")
    body = {"messages": [asks("Save it.")], "tools": TOOLS}
    cv.relay("sonnet", body)
    cv.relay("sonnet", body)
    assert [c["answer"] for c in score.candidates(cv, 10)] == ["Saved."]


@pytest.mark.parametrize("shadow,verdict", [("Tacoma.", "no idea"), (f"Use {KEY}.", VERDICT), ("Tacoma.", ProviderError("down"))])
def test_a_shadow_answer_without_a_verdict_is_kept_and_not_paid_for_again(make, fake, shadow, verdict):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5"}, prices={"openai:gpt-6-luna": {"input": 1000, "output": 1000}})
    fake.on("openai:gpt-6-luna", shadow).on("anthropic:claude-sonnet-5-5", verdict)
    judged(cv)
    assert score.shadow(cv).startswith("0 shadow")
    calls = len(fake.calls)
    assert score.shadow(cv).startswith("0 shadow") and len(fake.calls) == calls
    row = cv.lab.db.execute("SELECT * FROM scores WHERE shadow_of IS NOT NULL").fetchone()
    assert row["score"] is None and row["cost"] >= 0.15 and score.leaderboard(cv)["quick"].keys() == {"anthropic:claude-opus-5-5"}


@pytest.mark.parametrize("named", [{}, {"judge": "anthropic:claude-sonnet-5-5"}])
def test_a_shadow_answer_is_not_asked_for_when_no_other_vendor_can_judge_it(make, fake, monkeypatch, named):
    cv = make(slots=SLOTS, score={**ON, **named}, default_model="gpt")
    judged(cv)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    calls = len(fake.calls)
    said = score.shadow(cv)
    assert ("the judge anthropic:claude-sonnet-5-5 cannot be called (ANTHROPIC_API_KEY is not set)" if named else "No judge from another vendor") in said
    assert len(fake.calls) == calls


def test_a_judge_whose_vendor_refused_the_account_is_named(make, fake):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5"})
    judged(cv)
    cv.refused.add("anthropic")
    calls = len(fake.calls)
    assert "claude-sonnet-5-5 cannot be called (anthropic refused the account)" in score.shadow(cv) and len(fake.calls) == calls


@pytest.mark.parametrize("failure", [ProviderError("down"), AccountError("no credit")])
def test_a_judge_that_cannot_be_reached_stops_the_run_and_a_later_run_goes_on(make, fake, failure):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5"})
    for i in range(4):
        judged(cv, text=f"Name truck {i}.")
    calls = len(fake.calls)
    fake.on("anthropic:claude-sonnet-5-5", failure, VERDICT)
    assert "Stopped: the judge could not be asked" in score.shadow(cv, limit=2) and len(fake.calls) == calls + 2
    cv.refused.clear()
    assert score.shadow(cv, limit=2).startswith("2 shadow")


@pytest.mark.parametrize("reply", ["Tacoma.", ProviderError("down")])
def test_no_more_shadow_answers_than_the_limit_are_asked_for(make, fake, reply):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5"})
    for i in range(5):
        judged(cv, text=f"Name truck {i}.")
    fake.on("anthropic:claude-sonnet-5-5", "no idea").on("openai:gpt-6-luna", reply)
    score.shadow(cv, limit=2)
    assert sum(model == "openai:gpt-6-luna" for model, _ in fake.calls) == 2


def test_the_citation_check_skips_an_answer_given_one_from_a_private_model_you_named(make, fake):
    cv = make(slots=SLOTS)
    page = serpvet.Grounding(query="u", sources=[serpvet.Source(n=1, title="A", url="https://example.com/a", text="Prices fell.")], kind="read")
    fake.on("ollama:gemma3", "Offer Dana less than the last time.").on("anthropic:claude-sonnet-5-5", "Offer Dana less [1].")
    first = asks("What now?")
    cv.ask("ollama:gemma3", [first], thread="t")
    answer = cv.ask("sonnet", [first, {"role": "assistant", "content": "Offer Dana less than the last time."}, asks("Why?")], thread="t", grounding=page)
    calls = len(fake.calls)
    assert "the answer is private" in evidence.check_answer(cv, answer)[0].error and len(fake.calls) == calls
    cv.ask("sonnet", [asks("Why?"), {"role": "assistant", "content": "Offer Dana less [1]."}, asks("Sure?")], thread="t")
    assert score.candidates(cv, 10) == []  # one step further, without the first answer


def test_an_answer_logged_by_an_earlier_version_after_one_from_a_private_model_is_not_judged(make):
    cv = make(slots=SLOTS, score=ON)
    for thread, model in (("a", "ollama:gemma3"), ("b", "anthropic:claude-opus-5-5")):
        for question, by in (("What now?", model), ("And then?", "anthropic:claude-sonnet-5-5")):
            cv.store.add_turn(thread, "api", "user", question)
            cv.store.add_turn(thread, "api", "assistant", "Offer Dana less.", model=by, meta={"private": ""})
    assert {c["turn"] for c in score.candidates(cv, 10)} == {6, 8}  # the second conversation only


def test_tune_auto_counts_an_answer_with_two_scores_once(make):
    cv = make(slots=SLOTS, score=ON, router={"auto_tune": True, "min_scores": 20})
    route = cv.lab.propose_route("quick", "openai:gpt-6-luna", "x", "why", origin="scores")
    cv.lab.set_route_status(route, "accepted")
    cv.lab.put(f"route_before:{route}", "5")
    for turn in range(1, 5):
        cv.lab.add_score(turn, "openai:gpt-6-luna", "quick", "j", 1, False, "", 0.0)
        cv.lab.add_score(turn, "openai:gpt-6-luna", "fresh", evidence.CITATION_JUDGE + "m", 3, False, "", 0.0)
    assert "rolled back" not in tuning.auto(cv)
    cv.lab.add_score(9, "openai:gpt-6-luna", "quick", "j", 2, False, "", 0.0)
    assert "it scored 2.00 on 5 answers" in tuning.auto(cv)


def test_a_citation_check_judged_by_an_earlier_version_is_not_shadowed(make, fake):
    cv = make(slots=SLOTS, score=ON)
    answer = cv.ask("sonnet", [asks("SENTENCE: Prices fell.")], app="citation-check")
    cv.lab.add_score(answer.turn_id, answer.model, "general", "j", 4, True, "", 0.0)
    calls = len(fake.calls)
    assert score.shadow(cv).startswith("0 shadow") and len(fake.calls) == calls


def test_an_answer_scored_in_two_weeks_counts_in_the_first_one_only(make):
    cv, now, day = make(slots=SLOTS, score=ON), time.time(), 86400
    for turn, judge_name, mark, age in ((1, evidence.CITATION_JUDGE + "m", 5, 8), (1, "j", 3, 1), (2, "j", 2, 1)):
        cv.lab.add_score(turn, "openai:gpt-6-luna", "quick", judge_name, mark, True, "", 0.0)
        cv.lab.db.execute("UPDATE scores SET ts = ? WHERE id = (SELECT MAX(id) FROM scores)", (now - age * day,))
    week = care.weekly(cv, now)
    assert (week["judged_score_week_before"], week["judged_score"]) == (4.0, 2.0)
    assert score.leaderboard(cv, 7)["quick"]["openai:gpt-6-luna"]["n"] == 1 and score.leaderboard(cv, 30)["quick"]["openai:gpt-6-luna"]["n"] == 2


def test_a_question_the_shadow_model_keeps_failing_on_makes_room_for_the_others(make, fake):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5"})
    judged(cv, text="Name one truck.")
    judged(cv, text="Refuse this.")

    def answer(messages):
        if "Refuse" in messages[-1]["content"]:
            raise ProviderError("HTTP 400")
        return "Tacoma."

    fake.on("openai:gpt-6-luna", answer).on("anthropic:claude-sonnet-5-5", VERDICT)
    for i in range(12):  # more than the limit * 10 that one run looks at
        judged(cv, text=f"Refuse this, {i}.")
    assert "Not every question was answered: HTTP 400" in score.shadow(cv, limit=1)
    assert sum(score.shadow(cv, limit=1).startswith("1 shadow") for _ in range(14)) == 1


@pytest.mark.parametrize("down", ["outage", "no key"])
def test_no_question_is_lost_while_the_shadow_model_is_down(make, fake, monkeypatch, down):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5", "shadow_model": "xai:grok-4"})
    for i in range(3):
        judged(cv, text=f"Name truck {i}.")
    fake.on("anthropic:claude-sonnet-5-5", VERDICT)
    if down == "outage":
        monkeypatch.setenv("XAI_API_KEY", "x")
        fake.on("xai:grok-4", *[ProviderError("HTTP 503")] * 12, "Tacoma.")
    said = [score.shadow(cv) for _ in range(4)]
    assert all(("HTTP 503" if down == "outage" else "XAI_API_KEY is not set") in x for x in said)
    monkeypatch.setenv("XAI_API_KEY", "x")
    assert score.shadow(cv).startswith("3 shadow")


def test_a_question_over_the_spend_cap_does_not_use_up_the_limit(make, fake):
    cv = make(slots=SLOTS, score={**ON, "judge": "anthropic:claude-sonnet-5-5"}, limits={"max_usd_per_call": 1.0},
              prices={"openai:gpt-6-luna": {"input": 1000, "output": 0}})
    judged(cv, text="Name one truck.")
    judged(cv, text="Name one truck. " * 400)
    fake.on("anthropic:claude-sonnet-5-5", VERDICT)
    for _ in range(4):
        said = score.shadow(cv, limit=1)
    assert "per-call cap" in said and cv.lab.db.execute("SELECT COUNT(*) FROM scores WHERE shadow_of = 2").fetchone()[0] == 1
