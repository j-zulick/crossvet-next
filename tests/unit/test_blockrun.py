"""The opt-in BlockRun ranker: router-core may reorder the eligible ladder and nothing else.

Most tests run the real bridge (blockrun_bridge.mjs) with Node against a small fake router-core written here, so they
need no download; the last ones use the pinned router-core build when CROSSVET_BLOCKRUN_DIST points at it. No model is
called and nothing is billed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from crossvet import blockrun, routing
from crossvet.config import parse

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
REAL_DIST = os.environ.get("CROSSVET_BLOCKRUN_DIST", "")
needs_real = pytest.mark.skipif(not (NODE and REAL_DIST and Path(REAL_DIST).is_file()
                                     and blockrun.dist_sha256(REAL_DIST) == blockrun.PINNED_DIST_SHA256),
                                reason="CROSSVET_BLOCKRUN_DIST does not point at the pinned router-core build")

SLOTS = {"quick": ["openai:gpt-6-luna", "anthropic:claude-haiku-5-5", "ollama:gemma3"],
         "balanced": ["anthropic:claude-sonnet-5-5", "openai:gpt-6.1-terra"],
         "strong": ["anthropic:claude-opus-5-5", "openai:gpt-6.1-sol"], "private": ["ollama:gemma3"]}
QUICK = "What is the ZIP code of 707 S Washington Blvd, Sarasota?"
PRIVATE = "[private] my SSN is 123-45-6789, fill the credit form"
OUTSIDE = "xai/grok-4.7"

# A stand-in for router-core's dist/index.js. ``ROUTE`` decides what route() returns; it receives the options the
# bridge built, so a test can see exactly what router-core was allowed to see.
FAKE = """
export const DEFAULT_MODEL_CAPABILITIES = {"xai/grok-4.7": {}, "anthropic/claude-opus-5.5": {}};
export const DEFAULT_ROUTING_CONFIG = {strategy: "portfolio", tiers: {SIMPLE: {primary: "xai/grok-4.7", fallback: []}}};
export function route(prompt, system, maxOut, opts) {
  globalThis.SEEN = opts;
  %s
}
"""


def ask(text):
    return [{"role": "user", "content": text}]


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")


@pytest.fixture
def fake_dist(tmp_path, monkeypatch):
    """Write a fake router-core whose route() runs ``body``, and accept it as the pinned build."""

    def write(body: str) -> str:
        path = tmp_path / "index.js"
        path.write_text(FAKE % body)
        monkeypatch.setattr(blockrun, "PINNED_DIST_SHA256", blockrun.dist_sha256(path))
        return str(path)

    return write


def ranked(make, dist, **router):
    return make(slots=SLOTS, router={"ranker": "blockrun", "blockrun_dist": dist, **router})


def test_native_routing_is_the_default_and_loads_no_ranker(keys, make):
    cv = make(slots=SLOTS)
    assert cv.config.ranker == "native"
    d = cv.decide("auto", ask(QUICK))
    assert cv.orderer is None and d.native == [] and "ordering source" not in d.reason


def test_the_setting_is_checked():
    with pytest.raises(ValueError, match="native or blockrun"):
        parse({"router": {"ranker": "random"}}, "test")
    cfg = parse({"router": {"ranker": "blockrun", "blockrun_dist": "/x/index.js", "ranker_timeout": 2}}, "test")
    assert (cfg.ranker, cfg.blockrun_dist, cfg.ranker_timeout) == ("blockrun", "/x/index.js", 2)


def test_model_names_map_one_to_one():
    assert blockrun.blockrun_id("anthropic:claude-opus-5-5") == "anthropic/claude-opus-5.5"
    assert blockrun.blockrun_id("openai:gpt-6.1-sol") == "openai/gpt-6.1-sol"
    assert blockrun.blockrun_id("ollama:gemma3") == "ollama/gemma3"


@needs_node
def test_it_reorders_inside_the_ladder(keys, make, fake_dist):
    dist = fake_dist('const t = opts.config.tiers.SIMPLE; return {model: t.fallback.at(-1), candidates: [t.primary]};')
    cv = ranked(make, dist)
    d = cv.decide("auto", ask(QUICK))
    assert d.native and sorted(d.ladder) == sorted(d.native) and d.model == d.native[-1] != d.native[0]
    assert "ordering source chose" in d.reason and d.dropped == []


@needs_node
def test_explicit_selection_never_reaches_the_ranker(keys, make, fake, fake_dist, monkeypatch):
    cv = ranked(make, fake_dist('throw new Error("must not run")'))
    runs = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: runs.append(a) or pytest.fail("ranker ran"))
    answer = cv.ask("luna", ask(QUICK))
    assert answer.model == "openai:gpt-6-luna" and answer.decision is None and runs == []


def test_empty_eligibility_dispatches_nothing_and_never_asks_the_ranker(make, fake, fake_dist, monkeypatch):
    cloud = {k: [m for m in v if not m.startswith("ollama:")] for k, v in SLOTS.items() if k != "private"}
    cv = make(slots=cloud, router={"ranker": "blockrun", "blockrun_dist": fake_dist('throw new Error("must not run")')})
    # no keys: nothing in reach
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ranker ran"))
    with pytest.raises(ValueError, match="auto found no model it can call"):
        cv.ask("auto", ask(QUICK))
    assert fake.calls == []


@needs_node
def test_a_private_request_stays_private_whatever_the_ranker_returns(keys, make, fake_dist):
    dist = fake_dist(f'return {{model: "{OUTSIDE}", candidates: ["anthropic/claude-opus-5.5", "ollama/gemma3"]}};')
    cv = ranked(make, dist)
    d = cv.decide("auto", ask(PRIVATE))
    assert d.slot == "private" and d.ladder == ["ollama:gemma3"]
    seen = cv.orderer.last
    assert seen["dropped"] == [OUTSIDE, "anthropic/claude-opus-5.5"] and seen["order"] == ["ollama:gemma3"]


@needs_node
def test_router_core_only_sees_the_ladder(keys, make, fake_dist):
    dist = fake_dist('return {model: JSON.stringify({tiers: opts.config.tiers, off: opts.unavailableModels})};')
    cv = ranked(make, dist)
    d = cv.decide("auto", ask(QUICK))
    seen = json.loads(cv.orderer.last["upstream_model"])
    rc_ladder = {blockrun.blockrun_id(m) for m in d.native}
    for tier in seen["tiers"].values():
        assert {tier["primary"], *tier["fallback"]} == rc_ladder  # router-core's own pick (grok) was cut out
    assert OUTSIDE in seen["off"] and not rc_ladder & set(seen["off"])


@needs_node
def test_under_a_cap_an_unpriced_model_is_never_moved_first(keys, make, fake_dist):
    dist = fake_dist('return {model: "ollama/gemma3", candidates: []};')
    cv = make(slots=SLOTS, router={"ranker": "blockrun", "blockrun_dist": dist}, limits={"max_usd_per_call": 0.5})
    d = cv.decide("auto", ask(QUICK))
    assert d.ladder == d.native and d.model != "ollama:gemma3"
    assert "has no price while a per-call cap is set" in d.reason
    d.ladder = ["ollama:gemma3", *[m for m in d.native if m != "ollama:gemma3"]]  # as if it slipped through
    with pytest.raises(routing.GateRefused, match="has no price"):
        routing.gate(cv.config, d)
    uncapped = make(slots=SLOTS, router={"ranker": "blockrun", "blockrun_dist": dist}, limits={"max_usd_per_call": 0})
    assert uncapped.decide("auto", ask(QUICK)).model == "ollama:gemma3"  # no cap: a reorder is all it is


@needs_node
@pytest.mark.parametrize("body", ['return {model: 42, candidates: "x"};', 'return null;', 'throw new Error("boom");',
                                  'process.stdout.write("not json"); process.exit(0);'])
def test_an_invalid_result_keeps_crossvets_order(keys, make, fake_dist, body):
    cv = ranked(make, fake_dist(body))
    d = cv.decide("auto", ask(QUICK))
    assert d.ladder == d.native and d.dropped == []


@needs_node
def test_a_slow_ranker_times_out_and_crossvets_order_is_kept(keys, make, fake_dist):
    cv = ranked(make, fake_dist("for (;;) {}"), ranker_timeout=0.5)
    d = cv.decide("auto", ask(QUICK))
    assert d.ladder == d.native and "ordering source failed (TimeoutExpired)" in d.reason


@pytest.mark.parametrize("problem", ["no-file", "not-pinned", "no-node"])
def test_a_missing_dependency_keeps_crossvets_order(keys, make, tmp_path, monkeypatch, problem):
    dist = tmp_path / "index.js"
    if problem == "not-pinned":
        dist.write_text("export const route = () => ({});")
    if problem == "no-node":
        dist.write_text("x")
        monkeypatch.setattr(blockrun, "PINNED_DIST_SHA256", blockrun.dist_sha256(dist))
        monkeypatch.setattr(shutil, "which", lambda name: None)
    cv = ranked(make, str(dist))
    d = cv.decide("auto", ask(QUICK))
    assert d.ladder == d.native and "ordering source failed (RankerUnavailable)" in d.reason


@needs_node
def test_rollback_is_one_setting_and_restores_the_rules_exactly(keys, make, fake_dist):
    dist = fake_dist('const t = opts.config.tiers.SIMPLE; return {model: t.fallback.at(-1), candidates: []};')
    native = make(slots=SLOTS).decide("auto", ask(QUICK))
    assert ranked(make, dist).decide("auto", ask(QUICK)).ladder != native.ladder
    for off in ({}, {"ranker": "native", "blockrun_dist": dist}):
        back = make(slots=SLOTS, router=off).decide("auto", ask(QUICK))
        assert (back.ladder, back.reason) == (native.ladder, native.reason)


def test_claims_never_import_or_run_the_ranker(tmp_path):
    root = Path(__file__).resolve().parents[2]
    settings = tmp_path / "crossvet.toml"
    settings.write_text('[router]\nranker = "blockrun"\nblockrun_dist = "/nonexistent/index.js"\n')
    probe = f"""
import json, subprocess, sys
subprocess.run = lambda *a, **k: (_ for _ in ()).throw(SystemExit("a subprocess ran"))
from crossvet import cli
from crossvet.core import Crossvet
from crossvet.mcp_server import tools
assert cli.main(["claim", {str(root / "docs/examples/claim-decisions/supported-edit.json")!r}, "--json"]) == 0
cv = Crossvet()
out = json.loads(tools(cv)["decide_claim"](open({str(root / "docs/examples/claim-decisions/broad-saturday-claim.json")!r}).read()))
print("RESULT", out["decision"], cv.config.ranker, cv.orderer is None, "crossvet.blockrun" in sys.modules)
"""
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "CROSSVET_CONFIG": str(settings),
           "CROSSVET_DB": str(tmp_path / "chat.db")}
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, check=True)
    assert done.stdout.strip().splitlines()[-1] == "RESULT review_claim blockrun True False"


@needs_real
def test_the_pinned_router_core_reorders_without_adding(keys, make):
    prompts = ["hi", QUICK, "Prove that the sum of two even integers is even, step by step, with a formal lemma.",
               "Write a Python function to merge two sorted lists and add unit tests"]
    for text in prompts:
        stock = make(slots=SLOTS).decide("auto", ask(text))
        cv = ranked(make, REAL_DIST)
        d = cv.decide("auto", ask(text))
        assert sorted(d.ladder) == sorted(stock.ladder) and d.native == stock.ladder and d.dropped == []
        assert cv.orderer.last["dropped"] == [] and "ordering source chose" in d.reason


@needs_node
def test_crossvet_route_shows_the_same_ranked_choice_as_ask(keys, make, fake_dist, tmp_path, monkeypatch, capsys):
    from crossvet import cli

    dist = fake_dist('const t = opts.config.tiers.SIMPLE; return {model: t.fallback.at(-1), candidates: []};')
    settings = tmp_path / "crossvet.toml"
    slots = "\n".join(f"{k} = {json.dumps(v)}" for k, v in SLOTS.items())
    settings.write_text(f'[limits]\nmax_usd_per_call = 0\n[slots]\n{slots}\n[router]\nranker = "blockrun"\nblockrun_dist = "{dist}"\n')
    monkeypatch.setenv("CROSSVET_CONFIG", str(settings))
    assert cli.main(["route", QUICK]) == 0
    shown = capsys.readouterr().out
    expected = make(slots=SLOTS, router={"ranker": "blockrun", "blockrun_dist": dist},
                    limits={"max_usd_per_call": 0}).decide("auto", ask(QUICK))
    assert shown.startswith(f"{expected.model} answers") and "the ordering source chose" in shown
    settings.write_text(f'[limits]\nmax_usd_per_call = 0\n[slots]\n{slots}\n[router]\nranker = "native"\n')
    assert cli.main(["route", QUICK]) == 0
    assert "ordering source" not in capsys.readouterr().out



def put_back(cv, decision, model):
    """An over-cap model that gets back on the ladder is refused by the gate, also when the rules' ladder held it."""
    decision.ladder = [model, *decision.ladder]
    with pytest.raises(routing.GateRefused, match="did not choose"):
        routing.gate(cv.config, decision)
    decision.native = list(decision.ladder)
    with pytest.raises(routing.GateRefused, match="above the"):
        routing.gate(cv.config, decision)


def every_slot(*models):
    return {**{k: list(models) for k in ("quick", "balanced", "strong", "long", "vision", "reviewer")},
            "private": ["ollama:gemma3"]}


@needs_node
def test_a_long_conversation_counts_toward_the_cap_check(keys, make, fake_dist):
    # review finding: only the last message was counted, so an over-cap model could be moved first
    dist = fake_dist('return {model: "anthropic/claude-opus-5.5", candidates: []};')
    slots, cap = every_slot("openai:gpt-6-luna", "anthropic:claude-opus-5-5"), {"max_usd_per_call": 0.15}
    history = [{"role": "user", "content": "x" * 200_000}, {"role": "assistant", "content": "ok"},
               {"role": "user", "content": "Summarize the plan above for the team."}]
    native = make(slots=slots, limits=cap).decide("auto", history)
    cv = make(slots=slots, router={"ranker": "blockrun", "blockrun_dist": dist}, limits=cap)
    d = cv.decide("auto", history)
    assert native.model == "openai:gpt-6-luna" and d.ladder == native.ladder
    assert "left out: anthropic:claude-opus-5-5 could cost" in d.reason  # since 1.1 it is left out before the ranker runs
    put_back(cv, d, "anthropic:claude-opus-5-5")
    short = make(slots=slots, router={"ranker": "blockrun", "blockrun_dist": dist}, limits=cap).decide("auto", history[-1:])
    assert short.model == "anthropic:claude-opus-5-5"  # the same move is fine when the request is small


@needs_node
def test_an_over_cap_model_is_not_moved_into_a_fallback_place_either(keys, make, fake_dist):
    # review finding: only the first model was checked, so escalation could reach an over-cap fallback
    dist = fake_dist('return {model: "openai/gpt-6.1-terra", candidates: ["anthropic/claude-opus-5.5"]};')
    slots = every_slot("openai:gpt-6.1-terra", "anthropic:claude-haiku-5-5", "anthropic:claude-opus-5-5")
    cap = {"max_usd_per_call": 0.01}
    native = make(slots=slots, limits=cap).decide("auto", ask(QUICK))
    cv = make(slots=slots, router={"ranker": "blockrun", "blockrun_dist": dist}, limits=cap)
    d = cv.decide("auto", ask(QUICK))
    assert native.ladder == ["openai:gpt-6.1-terra", "anthropic:claude-haiku-5-5"]  # Opus is over the cap: left out
    assert d.ladder == native.ladder and "left out: anthropic:claude-opus-5-5 could cost" in d.reason
    put_back(cv, d, "anthropic:claude-opus-5-5")


@needs_node
def test_relay_tools_count_toward_the_cap_check(keys, make, fake, fake_dist):
    # review finding: the relay path checks the cap on messages plus tools, so routing must size it the same way
    dist = fake_dist('return {model: "anthropic/claude-opus-5.5", candidates: []};')
    slots, cap = every_slot("openai:gpt-6.1-terra", "anthropic:claude-opus-5-5"), {"max_usd_per_call": 0.15}
    tools = [{"type": "function", "function": {"name": f"t{i}", "description": "d" * 2000, "parameters": {}}}
             for i in range(100)]
    body = {"messages": ask("Summarize the discussion in three bullet points."), "tools": tools}
    _, native = make(slots=slots, limits=cap).relay("auto", body)
    _, answer = make(slots=slots, limits=cap, router={"ranker": "blockrun", "blockrun_dist": dist}).relay("auto", body)
    assert native.model == answer.model == "openai:gpt-6.1-terra"
    assert "left out: anthropic:claude-opus-5-5 could cost" in answer.decision["reason"]
    assert all(m != "anthropic:claude-opus-5-5" for m, *_ in fake.relayed)


@needs_node
def test_web_sources_count_toward_the_cap_check(keys, make, fake, fake_dist):
    # review finding: a grounded ask sends the sources too, so routing must size them
    from crossvet import serpvet

    dist = fake_dist('return {model: "anthropic/claude-opus-5.5", candidates: []};')
    slots, cap = every_slot("openai:gpt-6.1-terra", "anthropic:claude-opus-5-5"), {"max_usd_per_call": 0.15}
    grounding = serpvet.Grounding(query="q", sources=[serpvet.Source(n=i, title="t", url="https://example.com",
                                                                     text="s" * 20_000) for i in range(1, 11)])
    question = ask("Summarize the sources in three bullet points.")
    native = make(slots=slots, limits=cap).ask("auto", question, grounding=grounding)
    answer = make(slots=slots, limits=cap, router={"ranker": "blockrun", "blockrun_dist": dist}).ask(
        "auto", question, grounding=grounding)
    assert native.model == answer.model == "openai:gpt-6.1-terra"


@needs_node
def test_a_message_that_is_not_json_is_still_routed(keys, make, fake_dist):
    dist = fake_dist('return {model: "anthropic/claude-opus-5.5", candidates: []};')
    message = {"role": "user", "content": "Summarize briefly."}
    message["self"] = message  # a circular reference only a Python caller could build
    d = ranked(make, dist).decide("auto", [message])
    assert d.ladder and d.input_tokens > 0


# Review 2 finding R1: the relay forwards the caller's own output limit, so the cap must price that limit for the
# ranker check, the gate and dispatch alike. Haiku costs about $0.0200 at 40,000 output tokens, Luna $0.0040.
CHEAP, PROMOTED = "openai:gpt-6-luna", "anthropic:claude-haiku-5-5"
R1_PRICES = {CHEAP: {"input": 0.1, "output": 0.1}, PROMOTED: {"input": 0.1, "output": 0.5}}
R1_CAP = {"max_usd_per_call": 0.01}
LIMIT_FIELDS = {"max_tokens", "max_completion_tokens"}


def r1(make, dist=""):
    router = {"ranker": "blockrun", "blockrun_dist": dist} if dist else {}
    return make(slots=every_slot(CHEAP, PROMOTED), prices=R1_PRICES, limits=R1_CAP, router=router)


def relayed(cv, name, body, streaming):
    if not streaming:
        return cv.relay(name, body)[1]
    items = list(cv.relay_stream(name, body))
    return items[-1]


@needs_node
@pytest.mark.parametrize("streaming", [False, True], ids=["plain", "stream"])
@pytest.mark.parametrize("field", ["max_tokens", "max_completion_tokens"])
def test_auto_relay_prices_the_callers_output_limit(keys, make, fake, fake_dist, field, streaming):
    dist = fake_dist('return {model: "anthropic/claude-haiku-5.5", candidates: []};')
    assert r1(make).decide("auto", ask(QUICK)).ladder == [CHEAP, PROMOTED]  # the rules put Luna first
    big = {"messages": ask(QUICK), field: 40_000}
    answer = relayed(r1(make, dist), "auto", big, streaming)
    assert answer.model == CHEAP and "left out: anthropic:claude-haiku-5-5 could cost" in answer.decision["reason"]
    assert [m for m, *_ in fake.relayed] == [CHEAP]  # the over-cap model was never dispatched
    assert fake.relayed[0][1][field] == 40_000 and len(LIMIT_FIELDS & set(fake.relayed[0][1])) == 1
    fake.relayed.clear()
    small = {"messages": ask(QUICK), field: 1_000}
    answer = relayed(r1(make, dist), "auto", small, streaming)
    assert answer.model == PROMOTED and "chose anthropic:claude-haiku-5-5 first" in answer.decision["reason"]
    assert [m for m, *_ in fake.relayed] == [PROMOTED]  # an eligible under-cap promotion still goes through


@pytest.mark.parametrize("streaming", [False, True], ids=["plain", "stream"])
@pytest.mark.parametrize("field", ["max_tokens", "max_completion_tokens"])
def test_named_relay_prices_the_callers_output_limit(keys, make, fake, field, streaming):
    from crossvet.core import BudgetExceeded

    with pytest.raises(BudgetExceeded, match="could cost up to"):
        relayed(r1(make), PROMOTED, {"messages": ask(QUICK), field: 40_000}, streaming)
    assert fake.relayed == []
    answer = relayed(r1(make), PROMOTED, {"messages": ask(QUICK), field: 1_000}, streaming)
    assert answer.model == PROMOTED and [m for m, *_ in fake.relayed] == [PROMOTED]


@needs_node
def test_the_gate_prices_the_decisions_output_limit(keys, make, fake_dist):
    dist = fake_dist('return {model: "anthropic/claude-haiku-5.5", candidates: []};')
    cv = r1(make, dist)
    d = cv.decide("auto", ask(QUICK), output_tokens=1_000)
    assert d.ladder == [PROMOTED, CHEAP] and d.output_tokens == 1_000
    d.output_tokens = 40_000  # the same ladder for a request that asks for more output
    with pytest.raises(routing.GateRefused, match="claude-haiku-5-5 ahead of where the rules put it"):
        routing.gate(cv.config, d)


def test_the_output_limit_counted_is_the_one_sent(make):
    from crossvet.core import output_limit

    cfg = make().config  # [limits] max_output_tokens = 1000 in the test settings
    assert output_limit(cfg, {}) == 1000
    assert output_limit(cfg, {"max_tokens": 300}) == 300
    assert output_limit(cfg, {"max_completion_tokens": 40_000}) == 40_000
    assert output_limit(cfg, {"max_tokens": 500, "max_completion_tokens": 40_000}) == 40_000  # the larger counts
    assert output_limit(cfg, {"max_tokens": "40000"}) == 40_000
    for junk in (True, None, 0, -5, "lots", [1], float("inf")):
        assert output_limit(cfg, {"max_tokens": junk}) == 1000


@needs_node
@pytest.mark.parametrize("streaming", [False, True], ids=["plain", "stream"])
@pytest.mark.parametrize("asked", [None, 0, -1, "lots", "4e4"])
def test_a_limit_with_no_usable_value_is_sent_as_the_priced_default(keys, make, fake, fake_dist, asked, streaming):
    # review finding: null, zero or junk was priced at the default but forwarded as sent, i.e. with no bound
    dist = fake_dist('return {model: "anthropic/claude-haiku-5.5", candidates: []};')
    answer = relayed(r1(make, dist), "auto", {"messages": ask(QUICK), "max_tokens": asked}, streaming)
    assert answer.model == PROMOTED  # priced at 1,000 output tokens, Haiku is within the cap
    assert fake.relayed[-1][1]["max_tokens"] == 1000
    relayed(r1(make), PROMOTED, {"messages": ask(QUICK), "max_completion_tokens": asked}, streaming)
    assert fake.relayed[-1][1]["max_completion_tokens"] == 1000 and "max_tokens" not in fake.relayed[-1][1]


@pytest.mark.parametrize("streaming", [False, True], ids=["plain", "stream"])
def test_an_empty_field_cannot_hide_the_other_one(keys, make, fake, streaming):
    # review finding: {"max_completion_tokens": null, "max_tokens": 40000} was priced at 40,000 but OpenAI read the
    # null field first and sent no limit at all; now the one priced limit is the one sent
    from crossvet import relay
    from crossvet.core import BudgetExceeded

    body = {"messages": ask(QUICK), "max_completion_tokens": None, "max_tokens": 40_000}
    with pytest.raises(BudgetExceeded):
        relayed(r1(make), PROMOTED, body, streaming)
    assert fake.relayed == []
    answer = relayed(r1(make), CHEAP, body, streaming)
    sent = fake.relayed[-1][1]
    assert answer.model == CHEAP and sent["max_completion_tokens"] == 40_000 and "max_tokens" not in sent
    request = relay.to_responses_request({**sent, "model": "gpt-6-luna"}, None)[0]
    assert request["max_output_tokens"] == 40_000  # what OpenAI actually receives
