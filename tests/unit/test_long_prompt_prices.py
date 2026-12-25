"""A very long prompt costs more with some models: the caps and the log count what the vendor charges."""

from __future__ import annotations

import json
import subprocess
import time

import httpx
import pytest

from crossvet import blockrun, care, providers
from crossvet.config import KNOWN, LONG_PROMPT, PRICE_CHANGES, parse
from crossvet.core import BudgetExceeded
from crossvet.providers import Reply
from crossvet.routing import order

HAIKU, SOL, LUNA, OPUS = "anthropic:claude-haiku-5-5", "openai:gpt-6.1-sol", "openai:gpt-6-luna", "anthropic:claude-opus-5-5"
CHANGE = 1798761600.0  # 2027-01-01 00:00 UTC, when Gemini 3.7 Flash changes price
# threshold, the price up to it and above it: written out here, not read from the table under test
LONG = [(HAIKU, 100_000, (0.10, 0.50), (0.50, 2.50)), (SOL, 272_000, (2.0, 10.0), (4.0, 15.0)),
        ("openai:gpt-6.1-terra", 272_000, (1.0, 5.0), (2.0, 7.5)), (LUNA, 272_000, (0.10, 0.50), (0.20, 0.75)),
        ("openai:gpt-6.2-astra", 272_000, (8.0, 40.0), (16.0, 60.0)), ("openai:gpt-6.2-sol", 272_000, (2.0, 10.0), (4.0, 15.0))]


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")


def asks(text="Name one truck."):
    return [{"role": "user", "content": text}]


@pytest.mark.parametrize("model,most,short,long", LONG)
def test_above_the_threshold_the_whole_request_costs_more(model, most, short, long):
    cfg = parse({})
    assert cfg.price(model) == cfg.price(model, prompt_tokens=most) == short and cfg.price(model, prompt_tokens=most + 1) == long
    assert cfg.cost(model, most, 1000) == pytest.approx((most * short[0] + 1000 * short[1]) / 1e6)
    assert cfg.cost(model, most + 1, 1000) == pytest.approx(((most + 1) * long[0] + 1000 * long[1]) / 1e6)


def test_the_other_models_cost_the_same_at_every_length():
    cfg, others = parse({}), set(KNOWN) - {row[0] for row in LONG}
    assert len(others) == 4
    for model in others:
        for at in (CHANGE - 1, CHANGE):
            assert cfg.price(model, at, 1_000_000) == cfg.price(model, at)
    assert cfg.price("google:gemini-3.7-flash", CHANGE - 1, 1_000_000) == (0.75, 3.75)
    assert cfg.price("google:gemini-3.7-flash", CHANGE, 1_000_000) == (1.50, 7.50)
    assert cfg.price("google:unknown", prompt_tokens=1_000_000) is None


def test_the_table_of_long_prompts_is_sound():
    assert set(LONG_PROMPT) == {row[0] for row in LONG} and not set(LONG_PROMPT) & set(PRICE_CHANGES)
    for model, (most, dear_in, dear_out) in LONG_PROMPT.items():
        assert most > 0 and dear_in > KNOWN[model][0] and dear_out > KNOWN[model][1]


@pytest.mark.parametrize("yours", [(0.0, 0.0), (0.3, 0.9)])
def test_your_own_price_and_a_reported_cost_count_at_every_length(make, fake, yours):
    cv = make(prices={HAIKU: {"input": yours[0], "output": yours[1]}})
    assert cv.config.price(HAIKU, prompt_tokens=900_000) == yours
    fake.on(HAIKU, Reply("Tacoma.", HAIKU, 900_000, 10), Reply("Tacoma.", HAIKU, 900_000, 10, cost=0.123))
    assert cv.ask(HAIKU, asks()).cost == pytest.approx((900_000 * yours[0] + 10 * yours[1]) / 1e6)
    assert cv.ask(HAIKU, asks()).cost == 0.123


@pytest.mark.parametrize("streamed", [True, False])
def test_cached_tokens_count_toward_the_length_of_the_prompt(make, fake, streamed):
    def reply(writes):
        usage = {"input_tokens": 1000, "cache_read_input_tokens": 90_000, "cache_creation_input_tokens": writes}
        events = [{"type": "message_start", "message": {"model": "claude-haiku-5-5", "usage": usage}},
                  {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Tacoma."}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1000}}]
        whole = {"model": "claude-haiku-5-5", "content": [{"type": "text", "text": "Tacoma."}], "stop_reason": "end_turn",
                 "usage": {**usage, "output_tokens": 1000}}
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
        transport = httpx.MockTransport(lambda r: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
                                        if streamed else httpx.Response(200, json=whole))
        return list(providers.stream(HAIKU, asks(), 50, transport))[-1] if streamed else providers.call(HAIKU, asks(), 50, transport)

    cv = make()
    fake.on(HAIKU, reply(9000), reply(9001))
    assert cv.ask(HAIKU, asks()).cost == pytest.approx(0.0105)
    assert cv.ask(HAIKU, asks()).cost == pytest.approx((100_001 * 0.5 + 1000 * 2.5) / 1e6)
    costs = [r[0] for r in cv.store.db.execute("SELECT cost FROM turns WHERE role = 'assistant' ORDER BY id").fetchall()]
    assert costs == pytest.approx([0.0105, 0.0525005])  # the first one stays as it was logged


def test_a_long_answer_reaches_the_daily_cap(make, fake):
    cv = make(limits={"max_usd_per_day": 1.0})
    fake.on(SOL, Reply("Tacoma.", SOL, 300_000, 0))  # $1.20, not $0.60
    cv.ask(SOL, asks())
    with pytest.raises(BudgetExceeded, match="daily cap"):
        cv.ask(SOL, asks())
    assert len(fake.calls) == 1


@pytest.mark.parametrize("how", ["named", "auto", "relay"])
def test_the_cap_per_call_refuses_a_long_prompt_at_its_real_price(make, fake, how):
    cv = make(slots={name: [HAIKU] for name in ("quick", "balanced", "strong", "long")}, limits={"max_usd_per_call": 0.02})
    longest = 399_999 if how != "relay" else 399_999 - len(json.dumps(asks("")) + json.dumps([]))  # 100,000 tokens by estimate

    def send(chars):
        if how == "relay":
            return cv.relay(HAIKU, {"messages": asks("a" * chars), "max_tokens": 1000})
        return cv.ask(HAIKU if how == "named" else "auto", asks("a" * chars))

    send(longest)
    assert len(fake.calls) + len(fake.relayed) == 1
    with pytest.raises(BudgetExceeded, match="per-call cap"):
        send(longest + 1)
    assert len(fake.calls) + len(fake.relayed) == 1


def test_an_ordering_source_may_not_move_up_a_model_whose_long_price_is_over_the_cap(make):
    cv = make(slots={name: [LUNA, HAIKU] for name in ("quick", "balanced", "strong", "long")}, limits={"max_usd_per_call": 0.02})
    cv.orderer = lambda ladder, task: ladder[::-1]
    assert cv.decide("auto", asks("a" * 399_000)).model == HAIKU
    assert cv.decide("auto", asks("a" * 401_000)).model == LUNA  # Crossvet's own order is kept


def test_the_weekly_report_compares_each_answer_at_its_own_length(make, fake):
    cv = make(slots={"strong": [SOL]})
    fake.on(OPUS, Reply("Tacoma.", OPUS, 150_000, 1000), Reply("Tacoma.", OPUS, 300_000, 1000))
    cv.ask(OPUS, asks())
    cv.ask(OPUS, asks())
    week = care.weekly(cv, time.time() + 1)
    assert week["strongest"] == SOL and week["spend_if_strongest_usd"] == pytest.approx(0.31 + 1.215)


def test_the_menu_and_the_orders_go_by_the_normal_price(make, monkeypatch):
    cv, sent = make(models=[HAIKU, SOL]), []
    assert {m["model"]: m["price"] for m in cv.models()}[HAIKU] == (0.10, 0.50) and "$0.1 / $0.5 per M" in cv.models_text()
    assert order(cv.config, [SOL, HAIKU], "cheapest") == [HAIKU, SOL] and order(cv.config, [HAIKU, SOL], "best") == [SOL, HAIKU]
    ranker = blockrun.BlockRunRanker(cv.config)
    monkeypatch.setattr(ranker, "check", lambda: None)
    monkeypatch.setattr(ranker, "node", "node")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: sent.append(json.loads(k["input"]))
                        or subprocess.CompletedProcess(a, 0, json.dumps({"order": [HAIKU]}), ""))
    ranker([HAIKU, SOL], None, "a" * 2_000_000)
    assert sent[0]["prices"] == {HAIKU: [0.10, 0.50], SOL: [2.0, 10.0]}
