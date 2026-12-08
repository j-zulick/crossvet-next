# One reviewer or two, 2026-12-04

A keyless comparison on six frozen editorial cases: does a second, independent reviewer change the decision, and is the change right?

| | |
|---|---|
| Date | 2026-12-04 |
| Cases | 6 original, fictional editorial cases ([`cases.json`](cases.json)); no real organization, person, price or outcome |
| Verdicts | **Scripted fixture** ([`verdicts.json`](verdicts.json)): written by hand, not model answers |
| Answer key | [`answer_key.json`](answer_key.json), read only by the scorer, never part of an arm's input; its digest is pinned in [`manifest.json`](manifest.json) |
| Tokens | unknown: no model was called |
| Cost | $0 billed: no provider call, no network |
| Replay | `uv run python -m crossvet.two_arm docs/benchmarks/2026-12-04-two-arm` (add `--json` for the counts as JSON) |

- **Arm A** issues one verdict per case: approve, revise or hold, with the sources it cites.
- **Arm B** keeps that verdict and adds a reviewer's independent verdict with its own quotes, made from the same input. Crossvet reconciles them in code ([`src/crossvet/two_arm.py`](../../../src/crossvet/two_arm.py)): a proposed change is accepted only if every quote has at least four words (after trimming) and is found word for word in the source it names; otherwise the first verdict is held. An empty, one-character or three-word quote is not evidence.
- **Frozen inputs.** Each case carries `source_sha256` (its sources) and `input_sha256` (question and sources), both SHA-256 of JSON with sorted keys and no spaces. [`manifest.json`](manifest.json) pins the six case IDs, their order, each `input_sha256` and the answer key's digest (`answers_sha256`). Both arms and the key repeat the case ID and `input_sha256`. A changed source or question, a case ID or order that differs from the manifest or between the files, a changed answer key, or a missing or malformed file stops the run with exit code 2 before anything is scored.

## Decision table

| Case | Key | A: one verdict | Reviewer | B: reconciled | Change | Effect |
|---|---|---|---|---|---|---|
| eligible-part | approve | approve | approve | approve | none | no value: both right |
| omitted-condition | revise | approve | revise | revise | accepted | **justified**: the quote "Saturdays only after an appointment is confirmed" is in `html` |
| invited-vs-attended | hold | hold | approve | hold | held | **correct hold**: the reviewer's quote is not in `invites` |
| conflicting-price | hold | approve | hold | hold | accepted | **justified**: both fee quotes are in their sources |
| superseded-copy | revise | approve | approve | approve | none | shared miss: both cite only the superseded card |
| draft-ready | approve | approve | hold | hold | accepted | **harmful**: the quote is real but supports approval |

## Counts

| | Arm A | Arm B |
|---|---:|---:|
| Verdict attempts | 6 | 12 |
| Correct decisions (of 6) | 3 | 4 |
| Citations covering the key's sources (of 6) | 3 | 5 |
| Approvals the key does not support | 3 | 1 |

Arm B: 4 changes proposed; 3 accepted (2 justified, 1 harmful), 1 held (a correct hold); 1 case where the reviewer added nothing and 1 shared miss.

## Limits

- The verdicts are scripted to exercise each outcome; the counts describe this fixture and the reconciliation rule, not any model. A live run would need keys and is not part of this replay.
- The quote check shows a quote exists, not that it supports the decision: `draft-ready` is accepted and wrong. A second reviewer also does not fix a miss both share (`superseded-copy`).
- No token or cost figure is claimed: none was observed.
