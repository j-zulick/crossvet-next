# Does a search claim warrant a page change?

`crossvet claim` is a keyless check for an editor. Give it one claim seen in search, the page it would change, and one exact passage from a source. It returns one decision, a reason code, a sentence, and the evidence it used. It opens no network connection, reads no key and calls no model.

| Decision | When |
|---|---|
| `review_claim` | Search showed the claim for another page (`result_url`), the source is on another site, the source is another page on the same site and no `source_market` says which market it speaks for, the source speaks for another market (`source_market`), or no single sentence of the passage has every word the claim needs. Also when a passage or page sentence has every word but adds a negation, adds a number or time, or reverses the claim's numbers or times (`passage_may_contradict_claim`, `page_may_contradict_claim`) |
| `recheck_source` | The source is unavailable (`source_status` such as `404 Not Found`, `forbidden` or `unavailable`) or the passage is empty, the observation is older than `max_age_days` (default 90) or later than `as_of`, or the passage is not word for word in `source_text` |
| `no_change` | The passage supports the claim and one sentence of `page_text` already says it |
| `propose_update` | The passage supports the claim, the evidence is fresh and on target, and the page does not say it yet |

Checks run in this order, and the first that fails decides: target and market (`review_claim`), then whether the source is usable and fresh (`recheck_source`), then whether one passage sentence supports the claim (`review_claim`), then the page (`no_change`, or `review_claim` when a page sentence may contradict the claim), and otherwise `propose_update`. So a stale passage returns `recheck_source` even when it would also be too narrow.

## Try it

```bash
crossvet claim docs/examples/claim-decisions/broad-saturday-claim.json
crossvet claim docs/examples/claim-decisions/supported-edit.json --json
crossvet claim --schema
```

Run these from a clone. With an installed `crossvet` and no clone, read a packet from stdin:

```bash
curl -fsSL https://raw.githubusercontent.com/j-zulick/crossvet-next/v1.0.12/docs/examples/claim-decisions/supported-edit.json | crossvet claim - --json
```

The seven packets in `docs/examples/claim-decisions/` describe a fictional shop. They hold inputs only. The expected decisions are in `tests/unit/test_claims.py`.

## Worked example: does the saved passage support the edit?

The inputs are two of the saved example packets above: a fictional shop, a saved passage and a saved page, not a live site.

You edit the service page for Larkspur Auto Care in Tampa. People search for Saturday service. A saved passage from the shop's hours says: "Oil changes are available on Saturdays, 8am to noon. All other service is Monday to Friday." The page lists weekday hours only. You want to know whether the passage supports adding Saturday hours, and how much of a claim it supports.

1. **The broad claim is held.** "Open Saturdays for all service" ([broad-saturday-claim.json](examples/claim-decisions/broad-saturday-claim.json)) gets `review_claim` / `claim_broader_than_passage`. No sentence of the passage has every word of the claim, and the sentence about all other service says Monday to Friday. Do not publish it.
2. **The narrower claim is supported.** "Oil changes on Saturdays, 8am to noon" ([supported-edit.json](examples/claim-decisions/supported-edit.json)) gets `propose_update` / `supported`. One sentence of the passage has every word of the claim, and the page does not say it yet. An editor can add that line.

Neither decision edits the page. The check reads words; it does not read meaning (see [Limits](#limits)).

With the CLI, from a clone:

```bash
crossvet claim docs/examples/claim-decisions/broad-saturday-claim.json --json
crossvet claim docs/examples/claim-decisions/supported-edit.json --json
```

Shortened output (the `evidence` object is left out):

```
{"decision": "review_claim", "reason": "claim_broader_than_passage", "detail": "No sentence of the passage supports the whole claim; missing from the closest sentence: open, saturday."}
{"decision": "propose_update", "reason": "supported", "detail": "The passage from larkspur-auto.example/tampa/service supports the claim, and the page does not say it yet."}
```

In T3 Code, add the [settings entry](../integrations/t3/README.md), open a new thread and ask it to call `crossvet` `decide_claim` with the contents of each file. The MCP tool returns the same JSON as `--json`. On 2026-12-08 both T3 results matched the CLI on 1.0.0. Neither path needs a key or calls a model, so it costs nothing.

The cost side is separate: `crossvet demo` replays a recorded two-vendor chat with its prices and spend cap, offline ([the recorded run](live-runs/2026-11-26-v3.5.0.md)).

## Your own packet

Required: `claim`, `query`, `target_url`, `market`, `observed_at` (ISO 8601, when the passage was seen), `source_url`, `passage`.
Optional: `page_text`, `result_url`, `source_market`, `source_status` (`available`, `unavailable` or an HTTP code), `source_text`, `as_of` (default now, UTC), `max_age_days`.

Each field can also be given as a flag (`--target-url`, `--observed-at`, …), and a flag overrides the packet. `-` reads the packet from stdin. A malformed packet exits 2. The MCP tool `decide_claim` takes the same packet as a JSON string and returns the same JSON as `--json`.

## Limits

Support is a word check, not a reading. Every content word of the claim (stop words dropped, plurals folded, accents ignored) must be in one sentence of the passage, and the same test decides whether the page already says it. Because a word check cannot read, it holds a sentence for an editor rather than call it support when the sentence also has a negation the claim lacks ("not available on Saturdays"), a number or time the claim lacks ("$49, was $29"), or the claim's numbers and times in another order ("noon to 8am"). One such sentence holds the decision even if another sentence matches cleanly. The check is conservative, not complete: a sentence that limits the claim without those signals ("until March", "by appointment only", "we stopped oil changes on Saturdays, 8am to noon") can still pass. `review_claim` and `propose_update` are prompts for an editor, not edits.
