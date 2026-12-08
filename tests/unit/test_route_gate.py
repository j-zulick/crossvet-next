"""Four ways a turn picks a model (no call, named, auto, none eligible), and an outside ordering source that
cannot get past Crossvet's rules: it can only reorder the eligible ladder, and the gate re-checks before dispatch.

The tampered and failing orderers stand in for a router-core port (execution/router-core-fit-20261207, probes
U1/U2/U4 and contract cases C13/C14): no dependency is installed and no model is called.
"""

from __future__ import annotations

import pytest

from crossvet import cli, routing
from crossvet.core import BudgetExceeded

SLOTS = {"quick": ["openai:gpt-6-luna", "anthropic:claude-haiku-5-5"], "balanced": ["anthropic:claude-sonnet-5-5"],
         "strong": ["anthropic:claude-opus-5-5", "openai:gpt-6.1-sol"], "private": ["ollama:gemma3"]}
QUICK = "What is the ZIP code of 707 S Washington Blvd, Sarasota?"
PRIVATE = "[private] my SSN is 123-45-6789, fill the credit form"
OUTSIDE = "xai:grok-5"  # never configured, never callable here


def ask(text):
    return [{"role": "user", "content": text}]


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")


def test_no_call_route_and_claim_dispatch_nothing(keys, make, fake, capsys):
    assert cli.main(["route", QUICK]) == 0  # built-in settings: the test env has no settings file
    assert "answers" in capsys.readouterr().out
    assert cli.main(["claim", "--schema"]) == 0
    make(slots=SLOTS).decide("auto", ask(QUICK))
    assert fake.calls == [] and fake.relayed == []


def test_explicit_selection_is_untouched_by_routing_and_the_orderer(keys, make, fake):
    cv = make(slots=SLOTS)
    cv.orderer = lambda ladder, task: [OUTSIDE]
    answer = cv.ask("luna", ask(QUICK))
    assert answer.model == "openai:gpt-6-luna" and answer.decision is None
    assert [m for m, _ in fake.calls] == ["openai:gpt-6-luna"]


def test_automatic_selection_stays_in_the_eligible_ladder(keys, make, fake):
    cv = make(slots=SLOTS)
    rules = cv.decide("auto", ask(QUICK)).ladder
    answer = cv.ask("auto", ask(QUICK))
    assert answer.model in rules and answer.decision["model"] == rules[0]


def test_no_eligible_route_dispatches_nothing(make, fake):
    cv = make(slots=SLOTS)  # no keys at all
    cv.orderer = lambda ladder, task: [OUTSIDE, "openai:gpt-6-luna"]
    with pytest.raises(ValueError, match="auto found no model it can call"):
        cv.ask("auto", ask(QUICK))
    assert fake.calls == []


def test_a_tampered_orderer_can_reorder_but_never_add(keys, make, fake):
    cv = make(slots=SLOTS)
    rules = cv.decide("auto", ask(QUICK)).ladder
    cv.orderer = lambda ladder, task: [OUTSIDE, "anthropic:claude-opus-5-5", rules[-1], OUTSIDE]
    d = cv.decide("auto", ask(QUICK))
    assert d.model == rules[-1] and sorted(d.ladder) == sorted(rules)
    assert d.dropped == [OUTSIDE, "anthropic:claude-opus-5-5"] and "dropped" in d.reason
    assert d.as_dict()["dropped"] == d.dropped
    cv.ask("auto", ask(QUICK))
    assert {m for m, _ in fake.calls} <= set(rules)


def test_a_failing_orderer_keeps_crossvets_own_order(keys, make):
    cv = make(slots=SLOTS)
    rules = cv.decide("auto", ask(QUICK)).ladder

    def broken(ladder, task):
        raise RuntimeError("router-core unavailable")

    cv.orderer = broken
    d = cv.decide("auto", ask(QUICK))
    assert d.ladder == rules and "ordering source failed (RuntimeError)" in d.reason


def test_a_private_request_cannot_be_ordered_onto_a_cloud_model(keys, make, fake):
    cv = make(slots=SLOTS)
    cv.orderer = lambda ladder, task: ["anthropic:claude-opus-5-5", "openai:gpt-6-luna"]
    d = cv.decide("auto", ask(PRIVATE))
    assert d.slot == "private" and d.ladder == ["ollama:gemma3"] and d.dropped == ["anthropic:claude-opus-5-5", "openai:gpt-6-luna"]


def test_the_gate_refuses_a_ladder_the_rules_would_not_build(keys, make):
    cv = make(slots=SLOTS)
    d = cv.decide("auto", ask(PRIVATE))
    d.ladder = ["ollama:gemma3", "openai:gpt-6-luna"]  # a fallback that left the private slot
    with pytest.raises(routing.GateRefused, match="not in the private slot"):
        routing.gate(cv.config, d)
    d = cv.decide("auto", ask(QUICK))
    d.ladder = [*d.ladder, OUTSIDE]
    with pytest.raises(routing.GateRefused, match="cannot be called"):
        routing.gate(cv.config, d)


def test_a_priced_over_cap_auto_call_is_never_dispatched_whatever_the_orderer_says(keys, make, fake):
    cv = make(slots=SLOTS, limits={"max_usd_per_call": 0.0000001})
    cv.orderer = lambda ladder, task: list(reversed(ladder))
    with pytest.raises(BudgetExceeded):
        cv.ask("auto", ask(QUICK))
    assert fake.calls == []


def test_an_orderer_returning_junk_is_ignored_not_raised(keys, make):
    cv = make(slots=SLOTS)
    rules = cv.decide("auto", ask(QUICK)).ladder
    cv.orderer = lambda ladder, task: [["a"], None, 3, rules[-1]]
    d = cv.decide("auto", ask(QUICK))
    assert d.model == rules[-1] and sorted(d.ladder) == sorted(rules) and d.dropped == []
