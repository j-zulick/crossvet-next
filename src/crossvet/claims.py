"""Does a search claim warrant a page change? A keyless decision for an editor.

``crossvet claim PACKET.json`` (or the same fields as flags) reads one claim seen in search, the page it
would change, and one exact passage from a source, and returns one decision:

- ``no_change``: the target page already says what the claim says, and the passage supports it.
- ``recheck_source``: the evidence cannot be used as it stands: the source is unavailable, the passage
  is empty, the observation is stale or in the future, or the passage is not in the supplied source text.
- ``review_claim``: the claim does not fit this page or this evidence: wrong target page, wrong market,
  or a claim broader than the passage (no single sentence of the passage has every word the claim needs).
- ``propose_update``: the passage supports the claim, the evidence is fresh and on target, and the page
  does not say it yet.

Every decision carries a reason code, a sentence, and the evidence it rests on (matched and missing
terms, ages, normalized URLs, the passage's SHA-256). Checks run in a fixed order, and the first that
fails decides. Nothing here opens a network connection, reads a key, or calls a model; the packet
holds no expected answer.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

DECISIONS = ("no_change", "recheck_source", "review_claim", "propose_update")
SCHEMA_ID = "crossvet.claim-packet/v1"
DEFAULT_MAX_AGE_DAYS = 90
REQUIRED = ("claim", "query", "target_url", "market", "observed_at", "source_url", "passage")
OPTIONAL = {
    "page_text": "the target page's current text; without it the page is assumed not to say the claim yet",
    "result_url": "the URL search showed for the claim; must be the target page",
    "source_market": "the market the source speaks for; must equal market",
    "source_status": "available (default), unavailable, or an HTTP status code",
    "source_text": "the captured source; when given, the passage must be in it word for word",
    "as_of": "when the decision is made (default: now, UTC)",
    "max_age_days": f"how old the observation may be (default {DEFAULT_MAX_AGE_DAYS})",
}
UNAVAILABLE = ("unavailable", "gone", "removed", "blocked", "timeout", "error", "not found", "forbidden", "denied", "down", "false")

# Words that carry no claim of their own. Everything else in a claim must appear in the passage.
STOP = frozenset("""
a an and are as at be by for from has have in is it its of on or our the their this to was we were will with
you your us also now here there that these those which who
""".split())
# Words that can reverse a sentence. A supporting sentence with one the claim lacks is held for an editor.
NEGATIONS = frozenset("""
not no never none nothing nobody closed unavailable cannot cant isnt arent wasnt werent wont dont doesnt didnt
without except excluding nor discontinued suspended unless
""".split())
TIME_WORDS = frozenset(("noon", "midnight"))
# Words that widen a claim. They count as content words: a passage must say them too.
BROADENERS = frozenset("all every any always entire full whole".split())


class PacketError(ValueError):
    """The packet is malformed: a field is missing, empty where it must not be, or the wrong type."""


@dataclass(frozen=True)
class Decision:
    """One decision: what to do, a reason code, a sentence, and the evidence used."""

    decision: str
    reason: str
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Return the decision as a plain dict (the ``--json`` output)."""
        return asdict(self)


def schema() -> dict[str, Any]:
    """Return a JSON Schema for the packet."""
    props: dict[str, Any] = {name: {"type": "string", "minLength": 1} for name in REQUIRED}
    props["passage"] = {"type": "string", "description": "the exact passage from source_url; may be empty only if the source is unavailable"}
    props["observed_at"] = {"type": "string", "format": "date-time", "description": "when the passage was seen at source_url"}
    for name, text in OPTIONAL.items():
        props[name] = {"type": ["string", "integer"] if name in ("source_status", "max_age_days") else "string", "description": text}
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": SCHEMA_ID, "type": "object",
            "required": list(REQUIRED), "properties": props, "additionalProperties": True}


def _stem(word: str) -> str:
    """Fold plurals only (``saturdays`` -> ``saturday``, ``changes`` -> ``change``); tenses are left alone."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def terms(text: str) -> list[str]:
    """Content terms of ``text``: lowercased, accents dropped, stop words dropped, plurals folded (tenses are not)."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    words = re.findall(r"[a-z0-9]+(?:[-'][a-z0-9]+)*", plain)
    out: list[str] = []
    for w in words:
        w = w.replace("'", "")
        if w in STOP and w not in BROADENERS:
            continue
        s = _stem(w)
        if s not in out:
            out.append(s)
    return out


def _norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def norm_url(url: str) -> str:
    """Scheme-less, lowercase host without ``www.``, path without a trailing slash; query and fragment dropped."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = parts.path.rstrip("/") or "/"
    return f"{host}{path}"


def _host(url: str) -> str:
    return norm_url(url).split("/", 1)[0]


def sentences(text: str) -> list[str]:
    """Split text into sentences (and lines)."""
    return [x for x in re.split(r"(?<=[.!?;])\s+|\n+", text) if x.strip()]


def _ordered(term: str) -> bool:
    return any(c.isdigit() for c in term) or term in TIME_WORDS


def caveats(claim_terms: list[str], sentence: str) -> list[str]:
    """Return why a sentence that has every claim word may still not say the claim; [] when nothing stands out.

    The word check cannot read, so it holds a sentence that adds a negation the claim lacks, adds a number or
    time the claim lacks, or gives the claim's numbers and times in another order (``noon to 8am``).
    """
    got = terms(sentence)
    found: list[str] = []
    negations = [w for w in got if w in NEGATIONS and w not in claim_terms]
    if negations:
        found.append(f"a negation the claim lacks ({', '.join(negations)})")
    extra = [w for w in got if _ordered(w) and w not in claim_terms]
    if extra:
        found.append(f"numbers or times the claim lacks ({', '.join(extra)})")
    positions = [got.index(t) for t in claim_terms if _ordered(t) and t in got]
    if positions != sorted(positions):
        found.append("the claim's numbers or times in a different order")
    return found


def support(claim_terms: list[str], text: str) -> tuple[str, list[str], list[str], list[str]]:
    """Check ``text`` sentence by sentence; return (status, matched, missing, caveats).

    ``supported``: some sentence has every claim word and no such sentence carries a caveat. ``qualified``: a
    sentence with every claim word carries a caveat (its caveats are returned), so a clean sentence elsewhere
    cannot outvote it. ``missing``: no sentence has every word.
    """
    full = [x for x in sentences(text) if not [t for t in claim_terms if t not in set(terms(x))]]
    if not full:
        matched, missing = best_sentence(claim_terms, text)
        return "missing", matched, missing, []
    for sentence in full:
        held = caveats(claim_terms, sentence)
        if held:
            return "qualified", list(claim_terms), [], held
    return "supported", list(claim_terms), [], []


def best_sentence(claim_terms: list[str], text: str) -> tuple[list[str], list[str]]:
    """Return (matched, missing) claim terms for the sentence of ``text`` that misses the fewest."""
    best: list[str] = []
    missing = list(claim_terms)
    for sentence in sentences(text):
        got = set(terms(sentence))
        miss = [t for t in claim_terms if t not in got]
        if len(miss) < len(missing):
            best, missing = [t for t in claim_terms if t in got], miss
    return best, missing


def _time(value: str, name: str) -> datetime:
    try:
        t = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", value.strip()))
    except ValueError as exc:
        raise PacketError(f"{name} is not an ISO 8601 time: {value!r}") from exc
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def validate(packet: Any) -> dict[str, Any]:
    """Check the packet's shape and return a copy with defaults filled in."""
    if not isinstance(packet, dict):
        raise PacketError("the packet must be a JSON object")
    missing = [k for k in REQUIRED if k not in packet]
    if missing:
        raise PacketError(f"missing field(s): {', '.join(missing)}")
    for k in REQUIRED + tuple(OPTIONAL):
        v = packet.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (str, int))):
            raise PacketError(f"{k} must be a string")
    for k in REQUIRED:
        if k != "passage" and not str(packet[k]).strip():
            raise PacketError(f"{k} is empty")
    for k in ("target_url", "source_url", "result_url"):
        if k not in packet or packet[k] in (None, ""):
            continue
        try:
            ok = bool(urlsplit(str(packet[k])).hostname)
        except ValueError:
            ok = False
        if not ok:
            raise PacketError(f"{k} is not an absolute URL: {packet[k]!r}")
    p = dict(packet)
    p.setdefault("source_status", "available")
    p.setdefault("max_age_days", DEFAULT_MAX_AGE_DAYS)
    try:
        p["max_age_days"] = int(p["max_age_days"])
    except (TypeError, ValueError) as exc:
        raise PacketError("max_age_days must be a whole number") from exc
    _time(str(p["observed_at"]), "observed_at")
    if p.get("as_of"):
        _time(str(p["as_of"]), "as_of")
    return p


def _available(status: Any) -> bool:
    s = str(status).strip().lower()
    code = re.match(r"(\d{3})\b", s)
    if code:
        return 200 <= int(code.group(1)) < 400
    return s in ("", "available", "ok") or not any(word in s for word in UNAVAILABLE)


def decide(packet: Any, *, now: datetime | None = None) -> Decision:
    """Return the decision for one packet. Raises :class:`PacketError` for a malformed packet."""
    p = validate(packet)
    as_of = _time(str(p["as_of"]), "as_of") if p.get("as_of") else (now or datetime.now(UTC))
    observed = _time(str(p["observed_at"]), "observed_at")
    age_days = (as_of - observed).total_seconds() / 86400
    passage = str(p["passage"])
    claim_terms = terms(str(p["claim"]))
    passage_terms = set(terms(passage))
    ev: dict[str, Any] = {
        "query": p["query"],
        "target": norm_url(str(p["target_url"])),
        "source": norm_url(str(p["source_url"])),
        "market": p["market"],
        "observed_at": observed.isoformat(),
        "as_of": as_of.isoformat(),
        "age_days": round(age_days, 2),
        "max_age_days": p["max_age_days"],
        "passage_sha256": hashlib.sha256(passage.encode("utf-8")).hexdigest(),
        "claim_terms": claim_terms,
    }

    # 1. The claim must be about this page, in this market.
    if p.get("result_url") and norm_url(str(p["result_url"])) != ev["target"]:
        ev["result"] = norm_url(str(p["result_url"]))
        return Decision("review_claim", "target_mismatch",
                        f"Search showed this claim for {ev['result']}, not the target page {ev['target']}.", ev)
    if _host(str(p["source_url"])) != _host(str(p["target_url"])):
        return Decision("review_claim", "target_mismatch",
                        f"The source is on {_host(str(p['source_url']))}, not on the target's site {_host(str(p['target_url']))}; "
                        "only the site's own page can support an edit to it.", ev)
    if ev["source"] != ev["target"] and not p.get("source_market"):
        return Decision("review_claim", "target_mismatch",
                        f"The source is another page on the site ({ev['source']}), so it may speak for another location. "
                        "Set source_market to the market it speaks for to use it for this page.", ev)
    if p.get("source_market") and str(p["source_market"]).strip().lower() != str(p["market"]).strip().lower():
        ev["source_market"] = p["source_market"]
        return Decision("review_claim", "market_mismatch",
                        f"The source speaks for {p['source_market']!r}; the target page serves {p['market']!r}.", ev)

    # 2. The evidence must be usable as it stands.
    if not _available(p["source_status"]) or not passage.strip():
        ev["source_status"] = str(p["source_status"])
        why = "the passage is empty" if _available(p["source_status"]) else f"the source was {p['source_status']}"
        return Decision("recheck_source", "source_unavailable", f"No usable evidence: {why}. Re-read {ev['source']}.", ev)
    if age_days < 0:
        return Decision("recheck_source", "observed_in_future",
                        f"The passage is dated {observed.isoformat()}, after the decision time {as_of.isoformat()}; check the clock and re-read the source.", ev)
    if age_days > p["max_age_days"]:
        return Decision("recheck_source", "source_stale",
                        f"The passage was seen {age_days:.0f} days ago; the limit is {p['max_age_days']}. Re-read {ev['source']} before editing.", ev)
    if p.get("source_text") is not None:
        found = _norm_space(passage).lower() in _norm_space(str(p["source_text"])).lower()
        ev["passage_in_source_text"] = found
        if not found:
            return Decision("recheck_source", "passage_not_in_source",
                            "The passage is not in the captured source text word for word.", ev)

    # 3. The passage must say everything the claim says.
    # Every term must be in one sentence, so words from two different statements cannot add up to a claim.
    status, best, missing, held = support(claim_terms, passage)
    ev["matched_terms"] = best
    ev["missing_terms"] = missing
    ev["missing_from_whole_passage"] = [t for t in claim_terms if t not in passage_terms]
    if not claim_terms or missing:
        return Decision("review_claim", "claim_broader_than_passage",
                        "No sentence of the passage supports the whole claim; missing from the closest sentence: "
                        + (", ".join(missing) if missing else "(the claim has no content words)") + ".", ev)
    if status == "qualified":
        ev["passage_caveats"] = held
        return Decision("review_claim", "passage_may_contradict_claim",
                        "The passage has every word of the claim, but its sentence also has " + "; ".join(held)
                        + ". A word check cannot tell whether it supports or contradicts the claim, so an editor "
                        "must read the passage before any edit.", ev)

    # 4. Does the page already say it?
    if p.get("page_text") is not None:
        page_status, _, page_missing, page_held = support(claim_terms, str(p["page_text"]))  # same test as the passage
        ev["page_missing_terms"] = page_missing
        if page_status == "supported":
            return Decision("no_change", "page_already_matches",
                            "The target page already says what the claim says, and the passage supports it.", ev)
        if page_status == "qualified":
            ev["page_caveats"] = page_held
            return Decision("review_claim", "page_may_contradict_claim",
                            "The passage supports the claim, but the page's sentence with the same words also has "
                            + "; ".join(page_held) + ". It may say the opposite; an editor must compare them before "
                            "editing.", ev)
    return Decision("propose_update", "supported",
                    f"The passage from {ev['source']} supports the claim, and the page does not say it yet.", ev)


def render(d: Decision) -> str:
    """Return the decision as text for a terminal."""
    e = d.evidence
    lines = [f"{d.decision}  ({d.reason})", d.detail, "",
             f"  target   {e.get('target')}  market {e.get('market')}",
             f"  source   {e.get('source')}  seen {e.get('observed_at')}  age {e.get('age_days')} d (limit {e.get('max_age_days')})",
             f"  passage  sha256 {e.get('passage_sha256', '')[:16]}…"]
    if "matched_terms" in e:
        lines.append(f"  terms    matched {', '.join(e['matched_terms']) or '-'}; missing {', '.join(e['missing_terms']) or '-'}")
    lines.append("Keyless: no network, no model, nothing billed.")
    return "\n".join(lines)


def load_packet(path: str) -> Any:
    """Read a packet from a JSON file."""
    try:
        if path == "-":
            import sys

            return json.load(sys.stdin)
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise PacketError(f"{'stdin' if path == '-' else path} is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise PacketError(f"cannot read {path}: {exc.strerror or exc}") from exc
