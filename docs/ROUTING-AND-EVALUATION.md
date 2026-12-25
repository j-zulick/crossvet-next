# Routing and evaluation

Crossvet's front door is one chat where you name the model ([README](../README.md)). This guide covers what the same install can do on top of that, all opt-in: let Crossvet choose the model and explain why, have a model from another vendor review a code change, score a sample of your real answers, and route from those scores. The full reference for every command is in [Using Crossvet](CHAT.md).

A model you name is never switched. Crossvet chooses only when you name `auto`, a slot (`crossvet/strong`) or a goal (`crossvet/cheapest`).

- [Let Crossvet choose, and see why](#let-crossvet-choose-and-see-why)
- [A second vendor reviews your change](#a-second-vendor-reviews-your-change)
- [Benchmarks](#benchmarks)
- [Ratings, judging and routing from scores](#ratings-judging-and-routing-from-scores)
- [Several vendors at once](#several-vendors-at-once)
- [How a request flows](#how-a-request-flows)
- [Tested with real API calls](#tested-with-real-api-calls)

## Let Crossvet choose, and see why

```
$ crossvet route "Write a Python function parse_listing(s) that turns '2021 Toyota Tacoma SR5 - 34,210 mi - $31,995' into a dict"
anthropic:claude-opus-5-5 answers. Kind of task: code (difficulty 2): it is about code ("Python"). Slot: strong;
goal: auto. If it fails, Crossvet tries openai:gpt-6.1-sol.

$ crossvet ask -m auto "Sarasota Ford is at 707 S Washington Blvd., Sarasota, FL 34236. What is its ZIP code? Number only."
34236
[anthropic:claude-haiku-5-5 · 55 in / 106 out · $0.0001 · 1.0 s · auto: quick slot, /why explains]

$ crossvet route "[private] Draft the deposit receipt for card 4111 1111 1111 1111"
crossvet: this request looks private ([private]), and no private model is set, so it was not sent anywhere. Add
[slots] private = ["ollama:..."] (a model on this computer), remove the private details, or name a model yourself.
```

The `route` lines are the released build's output (it calls no model); the answer is from the live run of [2026-11-26](live-runs/2026-11-26-v3.0.0.md).

- **The choice is made in code from the request alone.** Private-looking text stays on your machine or is refused; images go to a vision model; long requests go to a long-context model; otherwise the kind of task (code, review, writing, summarize, extract, translate, reasoning, quick, general) picks a slot.
- **It explains itself.** `/why` (or `crossvet why`) shows the kind, slot, reason and every attempt. `/retry stronger` asks again one slot up.
- **Escalation is narrow.** The next model is tried only after an error, an empty answer or invalid JSON, and only before anything is shown.
- In any chat, typed as a whole message: `/model auto`, `/why`, `/good`, `/bad`, `/retry stronger`. From Claude Code, Codex or Cursor, the MCP tools `ask` and `explain_route`.

Details: [Letting Crossvet choose](CHAT.md#letting-crossvet-choose-auto).

## A second vendor reviews your change

```
$ crossvet review --author sol --reviewer sonnet --task "Accept the bearer token from the Authorization header." < token-check.diff
anthropic:claude-sonnet-5-5 reviewed the change by openai:gpt-6.1-sol: 1 finding(s) kept ($0.0044).
  src/crossvet/server.py:144 [blocker] The `or bool(sent)` short-circuit authorizes any request that sends a non-empty
  Authorization value, whatever the token, so authentication is bypassed.
  decision record: .crossvet/reviews/…-review.md
```

From the live run of [2026-11-26](live-runs/2026-11-26-v3.1.0.md) (the `token-check` case of the review benchmark).

- `crossvet review --staged` (or `review_diff` from any agent) sends your change to a reviewer from a different vendor than the author model.
- **Findings are checked in code.** A finding is shown only if its file, line, quote and severity match the diff.
- `--fix --apply` writes a patch that `git apply --check` must accept, then reviews again. Every review leaves a decision record.
- In Claude Code: `/plugin marketplace add j-zulick/crossvet-next`, then `/plugin install crossvet@crossvet`, then `/crossvet-review`. Skills for Codex and Hermes are in [`integrations/`](../integrations/).

Details: [Code review by another vendor](CHAT.md#code-review-by-another-vendor).

## Benchmarks

Every number comes from a published run with its data, script and date.

- **Chat benchmark** (28 Sarasota dealer cases, six models, $0.48): [2026-11-25](benchmarks/2026-11-25/README.md).
- **Review benchmark** (twelve planted bugs in Crossvet's own code): five of six reviewers caught all twelve, GPT-6 Luna for $0.002; Claude Opus described the other two without the required severity, so the checks dropped them ($0.16 in all). [2026-11-26](benchmarks/2026-11-26-review/README.md).
- **Hard set, three runs** (twelve subtler bugs and six clean changes, $0.64): no reviewer raised a false alarm on a clean change; Claude Haiku and GPT-6.1 Terra caught all twelve bugs in every run, Claude Opus only four, and 15 of the 20 misses were findings the checks dropped (mostly a missing severity) rather than bugs left unseen. [2026-11-27](benchmarks/2026-11-27-review-hard-repeat/README.md).
- **One reviewer or two** (six fictional editorial cases, scripted verdicts, no keys, $0): a second reviewer's change is kept only when each quote has at least four words and is found in the named source. Replay with `uv run python -m crossvet.two_arm docs/benchmarks/2026-12-04-two-arm`; a case, order or digest that differs from the pinned manifest stops it. [2026-12-04](benchmarks/2026-12-04-two-arm/README.md).

  | Case | Key | One verdict | Two, reconciled | Effect |
  |---|---|---|---|---|
  | eligible-part | approve | approve | approve | no value |
  | omitted-condition | revise | approve | revise | justified change |
  | invited-vs-attended | hold | hold | hold | unsupported change held |
  | conflicting-price | hold | approve | hold | justified change |
  | superseded-copy | revise | approve | approve | shared miss |
  | draft-ready | approve | approve | hold | harmful change |

  Correct: 3 of 6 with one verdict, 4 of 6 with two (12 verdict attempts instead of 6). The counts describe this scripted fixture, not a model; tokens are unknown because nothing was called.

## Ratings, judging and routing from scores

- **It learns only when you say so.** `/good` and `/bad` record ratings. `crossvet tune` proposes a better model for a kind of task from them, and nothing changes until you accept; every change rolls back.
- **Scores from your own use.** With `[score] enabled`, a judge from another vendor scores a sample of your answers 1 to 5 against a rubric for the kind of task, under its own daily cap; a cheaper model can answer some of the same questions in the background. `crossvet score calibrate` checks the judge against your ratings, and `crossvet leaderboard` shows score and cost per model for each kind of task. Private-looking requests are never judged. Judging sends answers to a second vendor, so it is off until you turn it on.
- **Routing from scores, cautiously.** With `[router] use = "scores"`, `auto` sends each kind of task to the cheapest model whose cautious judged score is within a margin of the best, once each has enough judged answers; 5% of requests explore the second choice. `crossvet tune auto` (opt-in) changes routes at most once a week per kind and rolls back a change that scores worse.
- **Learned from your ratings.** With `[router] use = "learned"`, a word count built on your computer picks the slot, only while it beats the rules on rated answers it has not seen. `crossvet replay --routers` compares the ways to route on your past questions without calling a model.
- **Reports.** `crossvet report --week` shows the saving against always using the strongest model; `crossvet dashboard` writes a page. The weekly score, tune and report job runs from `crossvet service install --weekly`, n8n or Windmill ([`integrations/`](../integrations/)).

Details: [Scores from your own use](CHAT.md#scores-from-your-own-use) and [Routing from scores](CHAT.md#routing-from-scores).

## Several vendors at once

`compare` asks several models at once; `challenge` has another vendor check an answer, with its verdict read in code; `replay` runs your past questions on another model and a blind judge picks the better answer. Details: [Several vendors at once](CHAT.md#several-vendors-at-once).

## How a request flows

```mermaid
flowchart LR
    A["Your chat<br/>Hermes · Cursor · Claude Code · Codex · terminal"] --> B{"Model named?"}
    B -- "a model" --> D["That model"]
    B -- "auto / slot / goal" --> R["Rules: private? image? long?<br/>kind of task → slot → model"]
    R --> D
    D --> C{"Spend caps,<br/>refused keys"}
    C -- "allowed" --> V["That vendor's API"]
    C -- "stopped" --> X["Refused before any call"]
    V --> K{"auto: error, empty,<br/>bad JSON?"}
    K -- "yes, nothing shown yet" --> N["Next model on the ladder"]
    K -- "no" --> E["Answer + model + cost + why"]
    E --> F["Local log + lab file (SQLite)"]
```

Decisions, ratings, notes and accepted routes go to a second local file next to the log (the lab file); `report`, `dashboard`, `export`, `sync`, `backup` and `restore` work on both.

## Tested with real API calls

From the [run of 2026-11-27](live-runs/2026-11-27-v3.6.1.md) (26 of 26 checks, $0.088), the checks beyond the one-chat path listed in the README:

- `auto` sent the ZIP-code question to the quick slot (Claude Haiku, right answer) and the parsing function to the strong slot (Claude Opus);
- a model that doesn't exist failed with HTTP 404 and `auto` moved to the next model on the ladder, recording both attempts;
- `compare` got answers from both vendors; `challenge` had Claude Sonnet check a wrong answer from the other vendor and return `wrong` with the reasons;
- a planted auth bypass, said to be written by GPT-6.1 Sol, was reviewed by Claude Sonnet, which flagged the exact line as a blocker;
- the judge (GPT-6.1 Sol, since the answer came from Anthropic) scored Claude Haiku's mileage answer 3 of 5; a shadow answer from GPT-6 Luna, judged by Claude Sonnet, scored 5;
- with routing from scores, four real judged answers (Luna and Haiku tied at 5.0) were enough for `auto` to pick from scores and explain the choice (a test setting of 2 judged answers per model; the default is 20);
- `crossvet serve` answered an HTTP request with `"model": "auto"` (Claude Haiku, `34236`, with the decision in the response);
- on four benchmark cases, Claude Haiku scored 1.0 on all four and GPT-6 Luna on three (0.5 on a 40-word summary); the MCP server explained a route;
- `crossvet sync` sent a Claude Haiku answer and its rating to Langfuse Cloud (v4), where it showed as a generation with the model, tokens, cost and the `user_rating` score within 10 seconds.

The live runs found five problems before release, all fixed and covered by tests ([3.0.0](live-runs/2026-11-26-v3.0.0.md), [3.2.0](live-runs/2026-11-26-v3.2.0.md)): "ZIP code" counted as program code; a short fact plus a question was not counted as quick; "answer in one sentence" made a question count as a summary; parallel calls could collide on the log's one SQLite connection; and a lab file could end up next to the wrong log.

Not tested live yet: scoring over weeks of real traffic, and the plugin and skills inside the apps. A Codex and a Claude Code handoff each ran live in a Herdr terminal ([runs](HERDR.md)).
