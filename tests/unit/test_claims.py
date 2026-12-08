"""``crossvet claim``: does a search claim warrant a page change? Expected answers live here, not in the packets."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from crossvet import claims, cli, mcp_server

EXAMPLES = Path(__file__).resolve().parents[2] / "docs" / "examples" / "claim-decisions"
EXPECTED = {
    "already-accurate": ("no_change", "page_already_matches"),
    "broad-saturday-claim": ("review_claim", "claim_broader_than_passage"),
    "stale-evidence": ("recheck_source", "source_stale"),
    "unavailable-source": ("recheck_source", "source_unavailable"),
    "wrong-target": ("review_claim", "target_mismatch"),
    "wrong-market": ("review_claim", "market_mismatch"),
    "supported-edit": ("propose_update", "supported"),
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("crossvet claim opened a network connection")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def packet(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text())


def test_every_example_has_an_expected_answer_and_no_answer_inside():
    assert sorted(p.stem for p in EXAMPLES.glob("*.json")) == sorted(EXPECTED)
    for name in EXPECTED:
        text = (EXAMPLES / f"{name}.json").read_text()
        for word in ("decision", "expected", "reason", *claims.DECISIONS):
            assert f'"{word}"' not in text, (name, word)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_example_decisions(name):
    d = claims.decide(packet(name))
    assert (d.decision, d.reason) == EXPECTED[name]
    assert d.decision in claims.DECISIONS and d.detail and d.evidence["passage_sha256"]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_cli_and_mcp_return_the_same_json(name, capsys, cv):
    assert cli.main(["claim", str(EXAMPLES / f"{name}.json"), "--json"]) == 0
    from_cli = json.loads(capsys.readouterr().out)
    from_mcp = json.loads(mcp_server.tools(cv)["decide_claim"](json.dumps(packet(name))))
    assert from_cli == from_mcp and from_cli["decision"] == EXPECTED[name][0]


def test_broad_claim_cannot_borrow_words_from_another_sentence():
    p = packet("broad-saturday-claim") | {"claim": "Saturday service for all"}
    d = claims.decide(p)
    assert d.decision == "review_claim" and d.evidence["missing_from_whole_passage"] == []


def test_flags_alone_make_a_packet(capsys):
    p = packet("supported-edit")
    argv = ["claim", "--json"] + [x for k in claims.REQUIRED + ("page_text", "as_of") for x in ("--" + k.replace("_", "-"), p[k])]
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["decision"] == "propose_update"


def test_flag_overrides_a_packet_field(capsys):
    assert cli.main(["claim", str(EXAMPLES / "supported-edit.json"), "--source-status", "unavailable", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["reason"] == "source_unavailable"


def test_passage_must_be_in_supplied_source_text():
    p = packet("supported-edit")
    assert claims.decide(p | {"source_text": "Hours. " + p["passage"]}).decision == "propose_update"
    d = claims.decide(p | {"source_text": "Oil changes are available on weekdays."})
    assert (d.decision, d.reason) == ("recheck_source", "passage_not_in_source")


def test_future_observation_and_age_limit():
    p = packet("supported-edit")
    assert claims.decide(p | {"observed_at": "2026-12-08T00:00:00Z"}).reason == "observed_in_future"
    assert claims.decide(packet("stale-evidence") | {"max_age_days": 365}).decision == "propose_update"


def test_off_site_source_is_wrong_target():
    p = packet("supported-edit") | {"source_url": "https://reviews.example/larkspur"}
    assert claims.decide(p).reason == "target_mismatch"


def test_http_error_status_is_unavailable_and_3xx_is_not():
    p = packet("supported-edit")
    assert claims.decide(p | {"source_status": 503}).reason == "source_unavailable"
    assert claims.decide(p | {"source_status": "301"}).decision == "propose_update"


@pytest.mark.parametrize("bad, words", [
    ({}, "missing field"),
    ({"target_url": "not a url"}, "absolute URL"),
    ({"observed_at": "yesterday"}, "ISO 8601"),
    ({"claim": "  "}, "claim is empty"),
])
def test_malformed_packets_exit_2(bad, words, tmp_path, capsys):
    p = {} if bad == {} else packet("supported-edit") | bad
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p))
    assert cli.main(["claim", str(f)]) == 2
    assert words in capsys.readouterr().err


def test_schema_lists_the_required_fields(capsys):
    assert cli.main(["claim", "--schema"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["required"] == list(claims.REQUIRED) and s["$id"] == claims.SCHEMA_ID


def test_text_output_says_keyless(capsys):
    assert cli.main(["claim", str(EXAMPLES / "wrong-market.json")]) == 0
    out = capsys.readouterr().out
    assert out.startswith("review_claim  (market_mismatch)") and "Keyless" in out


# Regression cases from the independent review of 051a773.

def test_another_page_on_the_same_site_needs_a_market():
    p = packet("supported-edit") | {"source_url": "https://larkspur-auto.example/orlando/service"}
    assert (claims.decide(p).decision, claims.decide(p).reason) == ("review_claim", "target_mismatch")
    assert claims.decide(p | {"source_market": "Orlando, FL"}).reason == "market_mismatch"
    assert claims.decide(p | {"source_market": "Tampa, FL"}).decision == "propose_update"


@pytest.mark.parametrize("status", ["404 Not Found", "403 Forbidden", "not found", "Unavailable", "503"])
def test_status_text_is_read(status):
    assert claims.decide(packet("supported-edit") | {"source_status": status}).reason == "source_unavailable"


def test_bools_are_not_strings_or_numbers():
    for field in ("source_status", "max_age_days"):
        with pytest.raises(claims.PacketError, match=field):
            claims.decide(packet("supported-edit") | {field: True})


@pytest.mark.parametrize("argv, stdin", [
    (["claim", "/nonexistent/packet.json"], ""),
    (["claim", "-"], "{bad"),
    (["claim", "SUPPORTED", "--source-url", "https://[::1/x"], ""),
])
def test_malformed_input_exits_2_without_a_traceback(argv, stdin, capsys, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    argv = [str(EXAMPLES / "supported-edit.json") if a == "SUPPORTED" else a for a in argv]
    assert cli.main(argv) == 2
    assert capsys.readouterr().err.startswith("crossvet claim: ")


def test_mcp_reports_a_bad_url_as_an_error_not_an_exception(cv):
    out = json.loads(mcp_server.tools(cv)["decide_claim"](json.dumps(packet("supported-edit") | {"source_url": "https://[::1/x"})))
    assert "absolute URL" in out["error"]


def test_page_words_spread_over_sentences_do_not_count_as_saying_it():
    p = packet("supported-edit") | {"page_text": "Oil changes weekdays. Tire service on Saturdays, 8am to noon."}
    assert claims.decide(p).decision == "propose_update"


def test_accents_lowercase_z_and_stdin(capsys, monkeypatch):
    import io

    p = packet("supported-edit") | {"claim": "Café open Saturdays", "passage": "The cafe is open Saturdays.",
                                     "observed_at": "2026-12-05T15:00:00z"}
    assert claims.decide(p).decision == "propose_update"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(packet("wrong-target"))))
    assert cli.main(["claim", "-", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["reason"] == "target_mismatch"


# Regression cases from Joseph's reproduction on the 3.11.0 wheel built from a4189cb: a passage or page sentence
# with every claim word can still say the opposite. The word check cannot read it, so it holds it for an editor.
CAVEATS = {
    "negation": ({}, "Oil changes are not available on Saturdays, 8am to noon.", "negation"),
    "changed-number": ({"claim": "Oil change $29"}, "Oil change $49, was $29.", "numbers or times the claim lacks (49)"),
    "reversed-time": ({"claim": "Oil changes 8am to noon"}, "Oil changes noon to 8am.", "different order"),
}


def both(p: dict, cv) -> dict:
    """Run one packet through the CLI (--json) and the MCP tool; they must agree."""
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(["claim", "--json", *[x for k, v in p.items() for x in ("--" + k.replace("_", "-"), str(v))]]) == 0
    from_cli = json.loads(out.getvalue())
    assert from_cli == json.loads(mcp_server.tools(cv)["decide_claim"](json.dumps(p)))
    return from_cli


def test_exact_reproduction_negated_passage_is_held(cv):
    p = packet("supported-edit") | {"passage": "Oil changes are not available on Saturdays, 8am to noon."}
    d = both(p, cv)
    assert (d["decision"], d["reason"]) == ("review_claim", "passage_may_contradict_claim")
    assert "negation the claim lacks (not)" in d["detail"] and "editor must read the passage" in d["detail"]


@pytest.mark.parametrize("case", sorted(CAVEATS))
def test_passage_caveats_hold_for_review(case, cv):
    change, passage, words = CAVEATS[case]
    d = both(packet("supported-edit") | change | {"passage": passage}, cv)
    assert (d["decision"], d["reason"]) == ("review_claim", "passage_may_contradict_claim")
    assert words in d["detail"] and d["evidence"]["passage_caveats"]


@pytest.mark.parametrize("case", sorted(CAVEATS))
def test_page_caveats_are_not_already_on_page(case, cv):
    change, sentence, words = CAVEATS[case]
    base = packet("supported-edit") | change
    clean = {"negation": base["passage"], "changed-number": "Oil change $29.", "reversed-time": "Oil changes 8am to noon."}[case]
    d = both(base | {"passage": clean, "page_text": sentence}, cv)
    assert (d["decision"], d["reason"]) == ("review_claim", "page_may_contradict_claim")
    assert words in d["detail"] and d["evidence"]["page_caveats"]
    assert both(base | {"passage": clean, "page_text": clean}, cv)["decision"] == "no_change"


def test_a_clean_sentence_cannot_outvote_a_contradicting_one(cv):
    p = packet("supported-edit") | {"passage": "Oil changes are available on Saturdays, 8am to noon. "
                                               "Oil changes are not available on Saturdays, 8am to noon, in December."}
    assert both(p, cv)["reason"] == "passage_may_contradict_claim"


def test_supported_edit_stays_a_positive_control(cv):
    d = both(packet("supported-edit"), cv)
    assert (d["decision"], d["reason"]) == ("propose_update", "supported") and "passage_caveats" not in d["evidence"]
    assert both(packet("already-accurate"), cv)["decision"] == "no_change"


def test_a_negated_claim_is_supported_by_a_negated_passage(cv):
    p = packet("supported-edit") | {"claim": "No oil changes on Sundays", "passage": "There are no oil changes on Sundays."}
    assert both(p, cv)["decision"] == "propose_update"
