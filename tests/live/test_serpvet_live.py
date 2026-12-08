"""Live checks against a real SerpVet (no model is called; SerpVet's own free engines only).

They run only with ``CROSSVET_LIVE=1`` and ``SERPVET_URL`` plus ``SERPVET_TOKEN`` set:

    CROSSVET_LIVE=1 uv run pytest tests/live/test_serpvet_live.py -q -rs

Each check records the response shape it saw to ``CROSSVET_SERPVET_FIXTURES`` (default
``serpvet-live.json``), so the offline fixtures can be replaced with real recordings. Searches use
``sources="open"`` so Google's daily budget is not spent.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from crossvet import serpvet

pytestmark = pytest.mark.skipif(os.environ.get("CROSSVET_LIVE") != "1" or not serpvet.configured(),
                                reason="needs CROSSVET_LIVE=1, SERPVET_URL and SERPVET_TOKEN")
RECORD = Path(os.environ.get("CROSSVET_SERPVET_FIXTURES", "serpvet-live.json"))
PEP = "https://peps.python.org/pep-0779/"  # the example SerpVet ships its research demo with


def record(name: str, data: dict) -> None:
    """Keep one live response per tool, with the date (the token is never in a response)."""
    seen = json.loads(RECORD.read_text()) if RECORD.exists() else {"_recorded": time.strftime("%Y-%m-%d")}
    seen[name] = data
    RECORD.write_text(json.dumps(seen, indent=1, ensure_ascii=False)[:2_000_000])


@pytest.fixture(scope="module")
def client() -> serpvet.Client:
    return serpvet.Client.from_config()


def test_status(client):
    s = client.status()
    record("status", s)
    assert s["status"] == "ok" and s.get("version")


def test_search_open_engines(client):
    r = client.search("used Toyota Tacoma prices Sarasota", sources="open", num=5)
    record("search_open", r)
    assert r["status"] in ("ok", "partial", "no_results")
    g = serpvet.from_search(r, "used Toyota Tacoma prices Sarasota")
    assert all(s.url.startswith("http") for s in g.sources)


def test_read(client):
    r = client.read(PEP, max_chars=2000)
    record("read", {**r, "text": r.get("text", "")[:2000]})
    assert r["status"] == "ok" and "779" in (r.get("title", "") + r.get("text", ""))


def test_research_and_verify(client):
    started = client.research("What does PEP 779 change about free-threaded Python?", depth=1, wait_seconds=0)
    record("research_started", started)
    job = started["job_id"]
    deadline = time.monotonic() + 300
    done = started
    while done.get("status") == "running" and time.monotonic() < deadline:
        time.sleep(10)
        done = client.research("What does PEP 779 change about free-threaded Python?", job_id=job, wait_seconds=30)
    record("research_done", done)
    assert done["status"] == "ok", done
    cite = next(c for f in done["findings"] for c in f["citations"] if len(c.get("quote") or "") >= 12)
    v = client.verify(job, cite["source_id"], cite["quote"][:600], done["findings"][0]["claim"])
    record("verify", v)
    assert v["support"]["verdict"] in serpvet.VERDICTS and v["quote"]["status"] in ("present_at_locator", "moved", "missing")
