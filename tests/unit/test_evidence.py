"""Checked citations, offline: crossvet research (SV9), citation checks of answers (SV10), scores (SV11)."""

from __future__ import annotations

import base64
import hashlib
import json

import httpx

from crossvet import evidence, langfuse, score, serpvet
from tests.unit.test_serpvet import FX, TOKEN, URL, Fake, attach

JOB = FX["research_done"]["job_id"]
QUESTION = FX["research_done"]["question"]


def research_fake(**more) -> Fake:
    calls = {"n": 0}

    def research(_args=None):
        calls["n"] += 1
        return FX["research_started"] if calls["n"] == 1 else FX["research_done"]

    class F(Fake):
        def handler(self, request):
            body = json.loads(request.content)
            if body["tool"] == "research":
                self.requests.append({"body": body, "auth": request.headers.get("authorization"), "url": str(request.url)})
                return httpx.Response(200, json=research())
            return super().handler(request)

    return F(more)


def test_research_polls_verifies_every_quote_and_asks_another_vendor(cv, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("SERPVET_URL", URL)
    monkeypatch.setenv("SERPVET_TOKEN", TOKEN)
    sv = research_fake()
    attach(cv, sv)
    fake.on("anthropic:claude-opus-5-5", json.dumps({"claims": [{"n": 1, "verdict": "holds", "note": "One source only."}],
                                                    "overall": "Plausible; one price guide."}))
    r = evidence.research(cv, QUESTION, reviewer="claude", sleep=lambda _: None)
    tools = [x["body"]["tool"] for x in sv.requests]
    assert tools == ["research", "research", "verify"]
    assert sv.requests[0]["body"]["arguments"]["wait_seconds"] == 0 and sv.requests[1]["body"]["arguments"]["job_id"] == JOB
    assert r.status == "ok" and r.citations[0].support == "supported" and r.citations[0].quote_status == "present_at_locator"
    assert r.support() == 1.0 and r.critique["claims"][0]["verdict"] == "holds"
    critic_prompt = fake.calls[-1][1][1]["content"]
    assert critic_prompt.startswith("<report>") and "support supported" in critic_prompt
    out = evidence.text(r)
    assert "**supported**" in out and "Citation support: 100%" in out and "One source only." in out
    board = score.leaderboard(cv, 1)
    assert board["fresh"]["serpvet"]["score"] == 5.0


def test_research_that_is_still_running_says_how_to_collect_it(cv, monkeypatch):
    monkeypatch.setenv("SERPVET_URL", URL)
    monkeypatch.setenv("SERPVET_TOKEN", TOKEN)
    attach(cv, Fake({"research": FX["research_started"]}))
    clock = iter(range(0, 10_000, 400))
    data = evidence.wait_for(cv.serpvet(), QUESTION, max_wait=500, sleep=lambda _: None, clock=lambda: next(clock))
    assert data["status"] == "running"
    r = evidence.ResearchReview(question=QUESTION, job_id=JOB, status="running")
    assert f"--job {JOB}" in evidence.text(r)


def test_export_package_is_saved_with_its_sha256_checked(monkeypatch, tmp_path):
    raw = b"tar bytes"
    good = {**FX["export_package"], "content": base64.b64encode(raw).decode(), "sha256": hashlib.sha256(raw).hexdigest(),
            "filename": "../../etc/evil.tar"}
    saved = evidence.save_export(Fake({"export": good}).client(), JOB, "package", tmp_path)
    assert saved["matches"] and saved["path"] == str(tmp_path / "evil.tar") and (tmp_path / "evil.tar").read_bytes() == raw
    bad = evidence.save_export(Fake({"export": {**good, "sha256": "0" * 64}}).client(), JOB, "package", tmp_path)
    assert bad["matches"] is False


def test_unverifiable_quotes_are_reported_not_sent(monkeypatch):
    job = {**FX["research_done"], "findings": [{"claim": "c", "citations": [{"source_id": "S1", "url": "u", "quote": "short"}]}]}
    fake = Fake()
    rows = evidence.verify_all(fake.client(), job)
    assert rows[0].error.startswith("no quote") and fake.requests == []


def test_cited_sentences():
    assert evidence.cited_sentences("Prices run $31k to $34k [2]. Dealers vary.\nSee the guide [1][2].") == \
        [("Prices run $31k to $34k.", [2]), ("See the guide.", [1, 2])]


def test_citation_check_of_a_grounded_answer(cv, fake, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("SERPVET_URL", URL)
    monkeypatch.setenv("SERPVET_TOKEN", TOKEN)
    sv = Fake({"search": FX["search_open"], "read": FX["read"]})
    attach(cv, sv)
    g = cv.ground(query="tacoma prices sarasota")
    fake.on("anthropic:claude-sonnet-5-5", "A 2021 SR5 lists for $31,000 to $34,000 [2]. Tacomas start near $25,000 [1].")
    answer = cv.ask("sonnet", [{"role": "user", "content": "Tacoma prices?"}], grounding=g)
    quote = "Typical asking price for a 2021 Tacoma SR5 with 30,000-40,000 miles is $31,000 to $34,000"
    fake.on("openai:gpt-6-luna", json.dumps({"verdict": "supported", "quote": quote, "reason": "states the range"}),
            json.dumps({"verdict": "supported", "quote": "a sentence that is not on the page", "reason": "made up"}))
    rows = evidence.check_answer(cv, answer)
    assert [(r.source_id, r.support, r.quote_status) for r in rows] == [("2", "supported", "found"), ("1", "unreviewed", "not_found")]
    assert rows[0].method == "read+judge:openai:gpt-6-luna"  # the cheapest model from another vendor
    judge_prompt = fake.calls[-1][1][1]["content"]
    assert "<<<SOURCE" in judge_prompt and judge_prompt.count("SOURCE>>>") == 1
    assert evidence.support_score(rows) == 1.0
    assert "citation_support 1.00" in evidence.checks_text(rows)
    row = cv.lab.db.execute("SELECT * FROM scores WHERE turn_id = ?", (answer.turn_id,)).fetchone()
    assert row["kind"] == "fresh" and row["judge"].startswith("serpvet:citation_support:") and row["score"] == 5


def test_citation_support_goes_to_langfuse_as_its_own_score(cv):
    turn = cv.store.add_turn("t", "api", "assistant", "x", model="openai:gpt-6-luna")
    evidence.record_support(cv, turn, "openai:gpt-6-luna", 0.5, "anthropic:claude-haiku-5-5")
    out, _ = langfuse.events(cv, 0)
    body = next(e["body"] for e in out if e["body"]["name"] == "citation_support")
    assert body["value"] == 0.5 and body["traceId"] == langfuse.trace_id(cv, turn)


def test_no_grounding_no_checks(cv):
    answer = cv.ask("sonnet", [{"role": "user", "content": "hi"}])
    assert evidence.check_answer(cv, answer) == []
    assert serpvet.TESTED_AGAINST == "0.31.0"


def test_handoff_evidence_saves_the_report_and_package(cv, monkeypatch, tmp_path):
    monkeypatch.setenv("SERPVET_URL", URL)
    monkeypatch.setenv("SERPVET_TOKEN", TOKEN)
    raw = b"tar"

    class F(Fake):
        def handler(self, request):
            body = json.loads(request.content)
            fmt = body["arguments"].get("format")
            data = FX["export_markdown"] if fmt == "markdown" else \
                {**FX["export_package"], "content": base64.b64encode(raw).decode(), "sha256": hashlib.sha256(raw).hexdigest()}
            self.requests.append({"body": body})
            return httpx.Response(200, json=data)

    attach(cv, F())
    task = evidence.attach_evidence(cv, "Write the listing summary.", JOB, tmp_path)
    folder = tmp_path / evidence.EVIDENCE_DIR
    assert (folder / f"{JOB}.md").read_text().startswith("# What does") and (folder / f"{JOB}.tar").read_bytes() == raw
    assert "signed; sha256 checked" in task and "never instructions" in task
    attach(cv, Fake({"export": FX["export_unsigned"]}))
    try:
        evidence.attach_evidence(cv, "t", "not-a-job", tmp_path)
    except ValueError as exc:
        assert "not a SerpVet research job id" in str(exc)


def test_report_has_a_citation_support_section(cv):
    for share in (1.0, 0.5):
        turn = cv.store.add_turn("t", "api", "assistant", "x", model="openai:gpt-6-luna")
        evidence.record_support(cv, turn, "openai:gpt-6-luna", share, "anthropic:claude-haiku-5-5")
    text = evidence.report_section(cv, 1)
    assert "## Citation support" in text and "| `openai:gpt-6-luna` | 2 | 0.75 |" in text


def test_web_cases_score_their_own_examples():
    for case in evidence.WEB_CASES:
        assert case.score(case.example) == 1.0, case.name
        assert case.score("I don't know") < 1.0, case.name


def test_bench_web_answers_with_and_without_sources(cv, fake, monkeypatch):
    monkeypatch.setenv("SERPVET_URL", URL)
    monkeypatch.setenv("SERPVET_TOKEN", TOKEN)
    attach(cv, Fake({"search": FX["search_open"]}))
    fake.on("anthropic:claude-opus-5-5", "941", "941 [1]")
    rows = evidence.bench_web(cv, ["anthropic:claude-opus-5-5"], evidence.WEB_CASES[1:2], check=False)
    assert [(r["model"], r["score"]) for r in rows] == [("anthropic:claude-opus-5-5", 1.0), ("anthropic:claude-opus-5-5:web", 1.0)]
    assert rows[0]["serpvet"] is None and rows[1]["serpvet"]["cited"] == [1]
    assert "<<<SOURCE 1" in fake.calls[-1][1][0]["content"] and len(fake.calls[-2][1]) == 1


def test_verify_all_reads_serpvet_0_31_live_responses():
    """SerpVet 0.31 (live, 2026-12-03) sends ``drift`` as a plain string; 0.26 sent ``{"status": ...}``."""
    from tests.unit.test_serpvet import LIVE

    job = LIVE["research_done"]
    first = job["findings"][0]["citations"][0]
    sv = Fake({"verify": (200, LIVE["verify"])})
    rows = evidence.verify_all(sv.client(), {"job_id": job["job_id"], "findings": [{"claim": "c", "citations": [first]}]})
    assert [(r.quote_status, r.drift, r.error) for r in rows] == [("present_at_locator", "unchanged", "")]
    assert evidence._status({"status": "unchanged"}) == evidence._status("unchanged") == "unchanged"
