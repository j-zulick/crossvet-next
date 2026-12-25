"""The two opt-in ways to name a slot: a small model for unclear requests, and a router learned from your ratings."""

from __future__ import annotations

import pytest

from crossvet import cli, learned, mcp_server, multi, score, tuning
from crossvet.config import parse
from crossvet.providers import ProviderError, Reply

LUNA, HAIKU = "openai:gpt-6-luna", "anthropic:claude-haiku-5-5"
SONNET, OPUS, SOL = "anthropic:claude-sonnet-5-5", "anthropic:claude-opus-5-5", "openai:gpt-6.1-sol"
GEMMA = "ollama:gemma3"
SLOTS = {"quick": [HAIKU, LUNA], "balanced": [SONNET], "strong": [OPUS]}
UNCLEAR = "My neighbour's boat keeps drifting."
IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")


def ask(text):
    return [{"role": "user", "content": text}]


def classify_calls(cv):
    return [t for t in cv.store.recent(500) if t.author == "classify" and t.role == "assistant"]


def sorting(make, **changes):
    router = {"classify_general": True, "classify_model": LUNA, **changes.pop("router", {})}
    return make(slots=changes.pop("slots", SLOTS), router=router, **changes)


# --- a small model names unclear requests ---

def through(cv, how, name, messages, **extra):
    if how == "ask":
        return cv.ask(name, messages, thread="t")
    if how == "relay":
        return cv.relay(name, {"messages": messages, **extra}, thread="t")[1]
    return list(cv.relay_stream(name, {"messages": messages, **extra}, thread="t"))[-1]


WAYS = pytest.mark.parametrize("how", ["ask", "relay", "relay_stream"])


@WAYS
def test_the_named_kind_chooses_the_slot_and_is_logged_apart(make, fake, how):
    fake.on(LUNA, Reply(text="code", model=LUNA, input_tokens=100, output_tokens=1, cost=0.25))
    cv = sorting(make)
    answer = through(cv, how, "auto", ask(UNCLEAR))
    assert (answer.model, answer.decision["kind"], answer.decision["slot"]) == (OPUS, "code", "strong")
    assert "a small model called it code" in answer.decision["reason"]
    [logged] = classify_calls(cv)
    assert logged.cost == 0.25 and logged.thread != "t" and cv.store.spent_today() >= 0.25
    through(cv, how, "auto", [*ask(UNCLEAR), {"role": "assistant", "content": "a"}, *ask(UNCLEAR)])
    assert len(classify_calls(cv)) == 1  # the same request again, as an agent sends it, is remembered


def test_it_is_off_by_default_and_uses_the_cheapest_quick_model(make, fake):
    cv = make(slots=SLOTS)
    assert cv.ask("auto", ask(UNCLEAR)).decision["kind"] == "general" and not classify_calls(cv)
    cv = make(slots=SLOTS, prices={HAIKU: {"input": 9, "output": 9}}, router={"classify_general": True})
    cv.ask("auto", ask(UNCLEAR))
    assert [t.model for t in classify_calls(cv)] == [LUNA]


@pytest.mark.parametrize(("name", "messages"), [
    ("auto", ask("Fix this python bug")), ("crossvet/strong", ask(UNCLEAR)), ("sonnet", ask(UNCLEAR)),
    ("auto", ask([{"type": "text", "text": UNCLEAR}, IMAGE])), ("auto", ask("lorem " * 100)), ("auto", ask("[private] " + UNCLEAR))])
@pytest.mark.parametrize("private_auto", [True, False])
def test_when_no_small_model_is_asked(make, fake, name, messages, private_auto):
    cv = sorting(make, slots={**SLOTS, "private": [GEMMA]}, router={"long_chars": 300, "private_auto": private_auto})
    cv.ask(name, messages)
    assert not classify_calls(cv)


@pytest.mark.parametrize("private_auto", [True, False])
def test_nothing_private_reaches_the_small_model(make, fake, private_auto):
    from crossvet import serpvet

    cv = sorting(make, slots={**SLOTS, "private": [GEMMA]}, router={"private_auto": private_auto})
    cv.relay("auto", {"messages": ask(UNCLEAR), "metadata": {"note": "[private] boat"}})
    cv.relay("auto", {"messages": [*ask(UNCLEAR), {"role": "tool", "tool_call_id": "c", "content": "[private] boat"}]})
    list(cv.relay_stream("auto", {"messages": [*ask("[private] boat"), {"role": "assistant", "content": "ok"}, *ask(UNCLEAR)]}))
    source = serpvet.Source(n=1, title="t", url="https://example.com", text="[private] boat")
    cv.ask("auto", ask(UNCLEAR), grounding=serpvet.Grounding(query="q", sources=[source]))
    assert not classify_calls(cv)
    # after an answer to a private request, and when /retry left that answer out
    fake.on(GEMMA, "The boat belongs to a neighbour with a long story.")
    first = cv.ask("crossvet/private", ask("[private] whose boat?"), thread="p")
    chat = [*ask("whose boat?"), {"role": "assistant", "content": first.text}]
    cv.ask("auto", [*chat, *ask(UNCLEAR)], thread="p")
    earlier = cv.private_answer(chat, "p")
    assert earlier
    cv.ask("auto", ask(UNCLEAR), thread="p", earlier=earlier)
    assert not classify_calls(cv)


@pytest.mark.parametrize("said", ["purple", "code, because it says so", "", ProviderError("HTTP 500")])
def test_a_useless_answer_leaves_the_rules_in_place(make, fake, said):
    fake.on(LUNA, said)
    cv = sorting(make)
    for _ in range(2):
        answer = cv.ask("auto", ask(UNCLEAR))
        assert (answer.model, answer.decision["kind"]) == (SONNET, "general")
    assert [m for m, _ in fake.calls].count(LUNA) == 1  # remembered too


def test_a_cap_on_the_small_model_does_not_stop_the_request(make, fake):
    cv = sorting(make, slots={**SLOTS, "balanced": [HAIKU]}, prices={LUNA: {"input": 900, "output": 900}}, limits={"max_usd_per_call": 0.1})
    assert cv.ask("auto", ask(UNCLEAR)).model == HAIKU and not classify_calls(cv)


def test_the_small_model_sees_at_most_4000_characters_and_the_orderer_sees_its_kind(make, fake):
    fake.on(LUNA, "writing")
    cv, seen = sorting(make), []
    cv.orderer = lambda ladder, task: seen.append(task.kind) or ladder
    cv.ask("auto", ask("boat " * 5000))
    sent = fake.calls[0][1][-1]["content"]
    assert sent.count("boat") <= 801 and seen == ["writing"]


def test_showing_a_route_never_calls_a_model(make, fake):
    cv = sorting(make)
    mcp_server.tools(cv)["explain_route"](UNCLEAR)
    cv.decide("auto", ask(UNCLEAR))
    assert fake.calls == []


@pytest.mark.parametrize("name", ["auto", "crossvet/quick", "crossvet/cheapest", "nothing", "acme:x"])
def test_classify_model_names_one_model(name):
    with pytest.raises(ValueError, match=r"\[router\] classify_model"):
        parse({"router": {"classify_model": name}})


def test_its_answers_are_never_judged_replayed_or_learned_from(make, fake):
    fake.on(LUNA, "code")
    cv = sorting(make)
    cv.ask("auto", ask(UNCLEAR))
    [turn] = classify_calls(cv)
    cv.lab.rate(turn.id, 1)
    assert turn.id not in [r["turn"] for r in score.candidates(cv, 50)] and turn.id not in [r["turn"] for r in multi.past_questions(cv, 50)]
    assert learned.examples(cv) == []


# --- learned from ratings ---

def rated(cv, text, rating, asked="auto"):
    answer = cv.ask(asked, ask(text))
    cv.lab.rate(answer.turn_id, rating)
    return answer


def boats(cv, n, rating=-1):
    """Requests about boats fail in balanced (so they teach strong); requests about cats are fine there."""
    for i in range(n):
        rated(cv, f"My neighbour's boat {i} drifts near the harbour." if i % 2 else f"My cat {i} sleeps on the sofa.", rating if i % 2 else 1)


def test_it_needs_enough_ratings_then_beats_the_rules(make, fake):
    cv = make(slots=SLOTS, router={"use": "learned"})
    boats(cv, 29)
    before = cv.decide("auto", ask("The boat drifts to the harbour."))
    assert before.slot == "balanced" and "needs 30 rated answers" in before.reason and "has 29" in before.reason
    rated(cv, "My neighbour's boat 29 drifts near the harbour.", -1)
    calls = len(fake.calls)
    after = cv.decide("auto", ask("The boat drifts to the harbour."))
    assert (after.slot, after.model) == ("strong", OPUS) and "right 6 times and the rules 3" in after.reason
    assert cv.decide("auto", ask("The cat sleeps on the sofa.")).slot == "balanced"
    assert len(fake.calls) == calls  # no model is asked
    assert "in use; on the newest 6 rated answers" in tuning.text(cv)


def test_no_better_than_the_rules_means_the_rules(make, fake):
    cv = make(slots=SLOTS, router={"use": "learned"})
    boats(cv, 40, rating=1)
    decision = cv.decide("auto", ask("The boat drifts to the harbour."))
    assert decision.slot == "balanced" and "not better than the rules" in decision.reason


def test_unsure_means_the_rules(make, fake):
    cv = make(slots=SLOTS, router={"use": "learned"})
    boats(cv, 40)
    decision = cv.decide("auto", ask("Zyx qwv."))
    assert decision.slot == "balanced" and "only" in decision.reason and "sure" in decision.reason


def test_off_unless_asked_for_and_never_over_what_comes_first(make, fake):
    cv = make(slots={**SLOTS, "private": [GEMMA], "vision": [SOL], "long": [SOL], "reviewer": [SOL]}, router={"use": "learned", "long_chars": 200})
    boats(cv, 40)
    boat = "The boat drifts to the harbour."
    assert cv.decide("auto", ask(boat)).slot == "strong"
    assert cv.decide("auto", ask("[private] " + boat)).ladder == [GEMMA]
    assert cv.decide("auto", ask([{"type": "text", "text": boat}, IMAGE])).slot == "vision"
    assert cv.decide("auto", ask(boat * 20)).slot == "long"
    assert cv.decide("auto", ask("Review this: " + boat)).slot == "reviewer"
    assert cv.decide("crossvet/quick", ask(boat)).slot == "quick"
    assert cv.decide("crossvet/cheapest", ask(boat)).slot == "balanced"
    cv.config.capabilities = {OPUS: {"context": 10}}
    cv.config.slots["strong"] = [OPUS, SOL]
    assert cv.decide("auto", ask(boat)).model == SOL  # what a model can take is still checked
    route = cv.lab.propose_route("general", LUNA, "", "test")
    cv.lab.set_route_status(route, "accepted")
    assert cv.decide("auto", ask(boat)).model == LUNA
    plain = make(slots=SLOTS)
    boats(plain, 40)
    assert plain.decide("auto", ask(boat)).slot == "balanced"


def test_what_is_an_example(make, fake):
    cv = make(slots={**SLOTS, "private": [GEMMA]})
    kept = rated(cv, "My cat sleeps.", 1)
    assert learned.examples(cv) == [("My cat sleeps.", "balanced")]
    cv.lab.rate(kept.turn_id, -1)  # the latest rating counts
    assert learned.examples(cv) == [("My cat sleeps.", "strong")]
    assert cv.learned().examples == 1
    rated(cv, "Prove this python function is correct.", -1)       # bad in strong teaches nothing
    rated(cv, "[private] my cat sleeps", 1)
    rated(cv, "My dog sleeps.", 1, asked="crossvet/quick")        # a slot you named
    rated(cv, "My dog sleeps.", 1, asked="sonnet")                # a model you named
    fake.on(SONNET, ProviderError("HTTP 500"), "fine")
    rated(cv, "My bird sleeps.", 1)                               # escalated: strong answered, not the slot
    cv.store.add_turn("old", "api", "user", "My fish sleeps.")
    old = cv.store.add_turn("old", "api", "assistant", "yes", SONNET, meta={})  # as logged before 1.0.7
    cv.lab.record_decision(old, "old", "auto", cv.decide("auto", ask("My fish sleeps.")).as_dict(), [{"model": SONNET, "outcome": "ok"}])
    cv.lab.rate(old, 1)
    assert learned.examples(cv) == [("My cat sleeps.", "strong")]


# --- the routers on your own history ---

def test_comparing_routers_calls_nothing_and_changes_nothing(make, fake):
    cv = make(slots=SLOTS, router={"use": "scores", "explore": 0.5})
    boats(cv, 40)
    fake.calls.clear()
    dump = lambda: ["\n".join(db.db.connection.iterdump()) for db in (cv.store, cv.lab)]  # noqa: E731
    before, settings = dump(), repr(cv.config)
    first = multi.compare_routers(cv)
    assert first == multi.compare_routers(cv) and fake.calls == [] and dump() == before and repr(cv.config) == settings
    rows = {r["router"]: r for r in first["routers"]}
    assert first["questions"] == 40 and (rows["rules"]["same"], rows["rules"]["good_kept"], rows["rules"]["good"]) == (40, 20, 20)
    assert (rows["rules"]["bad_moved"], rows["rules"]["bad"]) == (0, 20)
    assert (rows["learned"]["good_kept"], rows["learned"]["bad_moved"]) == (20, 20)
    text = multi.routers_text(first)
    assert "includes answers it learned from" in text and "right 8 times and the rules 4" in text
    assert "text of the last question alone" in text


def test_private_answers_are_left_out_of_the_comparison(make, fake):
    cv = make(slots={**SLOTS, "private": [GEMMA]})
    cv.ask("auto", ask("[private] my boat"))
    cv.ask("auto", ask("My cat sleeps."))
    result = multi.compare_routers(cv)
    assert (result["questions"], result["private"]) == (1, 1) and "1 left out: private" in multi.routers_text(result)


def test_replay_routers_on_the_command_line(make, monkeypatch, capsys):
    cv = make(slots=SLOTS)
    monkeypatch.setattr(cli, "_cv", lambda: cv)
    assert cli.main(["replay", "--routers"]) == 0 and "No past questions" in capsys.readouterr().out
    assert cli.main(["replay"]) == 2 and "-m MODEL" in capsys.readouterr().err
    cv.ask("auto", ask("My cat sleeps."))
    assert cli.main(["replay", "--routers", "-n", "5"]) == 0 and "last 1 questions" in capsys.readouterr().out


def test_crossvet_route_shows_the_learned_router(make, monkeypatch, capsys):
    cv = make(slots=SLOTS, router={"use": "learned"})
    boats(cv, 40)
    monkeypatch.setattr(cli, "_cv", lambda: cv)
    monkeypatch.setattr("crossvet.config.load", lambda: cv.config)
    assert cli.main(["route", "The boat drifts to the harbour."]) == 0
    assert "your ratings say strong" in capsys.readouterr().out
