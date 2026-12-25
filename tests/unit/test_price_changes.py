"""An announced price change counts from its day on, in a running server too, so that the spend caps stay right."""

from __future__ import annotations

import time

import pytest

from crossvet import care, cli, providers
from crossvet.config import KNOWN, PRICE_CHANGES, parse
from crossvet.core import BudgetExceeded
from crossvet.providers import Reply
from crossvet.routing import order

GEMINI = "google:gemini-3.7-flash"
CHANGE = 1798761600.0  # 2027-01-01 00:00 UTC
OLD, NEW = (0.75, 3.75), (1.50, 7.50)
SLOTS = {"quick": [GEMINI], "balanced": [GEMINI], "strong": [GEMINI]}


@pytest.fixture
def clock(monkeypatch):
    """Return ``clock(ts)``, which sets the time for the code under test, in New York."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    now, local = [CHANGE - 1], time.localtime
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(time, "localtime", lambda s=None: local(now[0] if s is None else s))
    monkeypatch.setenv("GOOGLE_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    yield lambda ts: now.__setitem__(0, ts)
    monkeypatch.undo()
    time.tzset()


def million(model=GEMINI, **more):
    return Reply("Tacoma.", model, 1_000_000, 100_000, **more)


ASK = [{"role": "user", "content": "Name one truck."}]


def test_the_price_changes_at_midnight_utc(clock):
    cfg = parse({})
    for ts, price in ((CHANGE - 1, OLD), (CHANGE, NEW), (CHANGE + 1, NEW)):
        clock(ts)
        assert cfg.price(GEMINI) == price and cfg.cost(GEMINI, 1_000_000, 100_000) == pytest.approx(price[0] + price[1] / 10)
        assert (cfg.price(GEMINI, CHANGE - 1), cfg.price(GEMINI, CHANGE), cfg.price(GEMINI, 0)) == (OLD, NEW, OLD)


def test_no_other_built_in_price_changes(clock):
    cfg = parse({})
    for model, known in KNOWN.items():
        assert len(known) == 3 and cfg.price(model, CHANGE - 1) == known[:2]
        if model != GEMINI:
            assert cfg.price(model, CHANGE) == cfg.price(model, CHANGE + 9e8) == known[:2]
    assert cfg.price("google:unknown", CHANGE) is None


def test_the_table_of_changes_is_in_order_and_for_known_models():
    for model, changes in PRICE_CHANGES.items():
        starts = [start for start, _, _ in changes]
        assert model in KNOWN and starts and starts == sorted(set(starts)) and all(s.tzinfo for s in starts)
        assert all(new_in > 0 and new_out > 0 for _, new_in, new_out in changes)


def test_a_running_server_logs_the_new_price_and_keeps_what_it_logged(make, fake, clock):
    cv = make()
    fake.on(GEMINI, million())
    assert cv.ask(GEMINI, ASK).cost == pytest.approx(1.125)
    clock(CHANGE)
    assert cv.ask(GEMINI, ASK).cost == pytest.approx(2.25)
    costs = [r[0] for r in cv.store.db.execute("SELECT cost FROM turns WHERE role = 'assistant' ORDER BY id").fetchall()]
    assert costs == pytest.approx([1.125, 2.25])


def test_a_call_across_the_change_is_logged_at_the_new_price(make, fake, clock):
    cv = make()
    fake.on(GEMINI, lambda messages: clock(CHANGE) or million())
    assert cv.ask(GEMINI, ASK).cost == pytest.approx(2.25)


@pytest.mark.parametrize("how", ["named", "relay", "auto"])
def test_the_cap_per_call_refuses_at_the_new_price_what_it_allowed_before(make, fake, clock, how):
    cv = make(slots=SLOTS, limits={"max_usd_per_call": 0.05, "max_output_tokens": 10_000 if how != "relay" else 10})

    def send():
        if how == "relay":
            return cv.relay(GEMINI, {"messages": ASK, "max_tokens": 10_000})
        return cv.ask(GEMINI, ASK) if how == "named" else cv.ask("auto", ASK)

    send()
    clock(CHANGE)
    sent = len(fake.calls) + len(fake.relayed)
    with pytest.raises(BudgetExceeded, match="per-call cap"):
        send()
    assert len(fake.calls) + len(fake.relayed) == sent == 1


def test_an_ordering_source_may_not_move_it_up_once_it_is_over_the_cap(make, clock):
    luna = "openai:gpt-6-luna"
    cv = make(slots={name: [luna, GEMINI] for name in SLOTS}, limits={"max_usd_per_call": 0.05, "max_output_tokens": 10_000})
    cv.orderer = lambda ladder, task: ladder[::-1]
    assert cv.decide("auto", ASK).model == GEMINI
    clock(CHANGE)
    assert cv.decide("auto", ASK).model == luna  # Crossvet's own order is kept


def test_the_daily_cap_counts_each_answer_at_its_own_price(make, fake, clock):
    cv = make(limits={"max_usd_per_day": 3.3})
    fake.on(GEMINI, million())
    clock(CHANGE - 3600)  # Dec 31, 18:00 in New York
    cv.ask(GEMINI, ASK)
    clock(CHANGE + 3600)  # still Dec 31 there
    cv.ask(GEMINI, ASK)
    assert cv.store.spent_today() == pytest.approx(3.375)
    with pytest.raises(BudgetExceeded, match="daily cap"):
        cv.ask(GEMINI, ASK)
    assert len(fake.calls) == 2


@pytest.mark.parametrize("yours", [(0.0, 0.0), (0.2, 0.4)])
def test_your_own_price_and_a_reported_cost_come_first(make, fake, clock, yours):
    cv = make(prices={GEMINI: {"input": yours[0], "output": yours[1]}})
    fake.on(GEMINI, million(cost=0.123))
    for ts in (CHANGE - 1, CHANGE):
        clock(ts)
        assert cv.config.price(GEMINI) == yours and cv.ask(GEMINI, ASK).cost == 0.123


def test_the_menu_shows_the_price_of_today(make, clock, capsys, tmp_path, monkeypatch):
    cv = make(models=[GEMINI])
    file = tmp_path / "crossvet.toml"
    file.write_text(f'models = ["{GEMINI}"]\n')
    monkeypatch.setenv("CROSSVET_CONFIG", str(file))
    for ts, price, shown in ((CHANGE - 1, OLD, "$0.75 / $3.75"), (CHANGE, NEW, "$1.5 / $7.5")):
        clock(ts)
        assert next(m["price"] for m in cv.models() if m["model"] == GEMINI) == price
        cli.main(["models"])
        assert shown in capsys.readouterr().out


def test_cheapest_and_best_go_by_the_price_of_today(clock):
    cfg, terra = parse({}), "openai:gpt-6.1-terra"
    assert order(cfg, [terra, GEMINI], "cheapest") == [GEMINI, terra] and order(cfg, [GEMINI, terra], "best") == [terra, GEMINI]
    clock(CHANGE)
    assert order(cfg, [GEMINI, terra], "cheapest") == [terra, GEMINI] and order(cfg, [terra, GEMINI], "best") == [GEMINI, terra]


def test_the_weekly_report_compares_each_answer_at_the_price_of_its_day(make, fake, clock):
    cv = make(slots=SLOTS)
    fake.on(GEMINI, million())
    for ts in (CHANGE - 60, CHANGE + 60):
        clock(ts)
        cv.ask(GEMINI, ASK)
    week = care.weekly(cv, CHANGE + 120)
    assert week["strongest"] == GEMINI and providers.available("google")
    assert week["spend_if_strongest_usd"] == pytest.approx(3.375) and week["saved_usd"] == pytest.approx(0)
