# Crossvet with its two forks: one command, no key

Crossvet works with two open-source projects, each kept as a fork on this account: [router-core](https://github.com/j-zulick/router-core) (BlockRun's router, used as Crossvet's opt-in ranker) and [T3 Code](https://github.com/j-zulick/t3code) (a desktop app for coding agents that starts Crossvet as an MCP server). This demo shows both. It sends no request to any model, needs no key and costs nothing.

```bash
git clone https://github.com/j-zulick/crossvet-next.git && cd crossvet-next
uv sync
uv run python docs/examples/two-forks/demo_forks.py                            # clones router-core at the pinned commit
uv run python docs/examples/two-forks/demo_forks.py --router-core ~/router-core  # or copies a checkout you have
```

It needs git and Node 20.19 or later, and exits 1 if any check fails. It works in a temporary folder: a checkout you pass with `--router-core` is copied there, so its branch and files are left as they were. That checkout needs the pinned commit `c3be611`.

## What it shows

1. **router-core as the ranker** ([docs/BLOCKRUN.md](../../BLOCKRUN.md)). Three requests are routed twice, with Crossvet's own order and with `[router] ranker = "blockrun"`. router-core may change the order of the models Crossvet's rules chose, never add one. Two more checks: a router-core build that isn't the pinned one is refused and Crossvet keeps its own order, and a request that looks private is not sent anywhere and never reaches the ranker.
2. **Crossvet the way T3 Code starts it** ([integrations/t3](../../../integrations/t3/README.md)). The demo starts `crossvet mcp` over stdio, the command and arguments of T3 Code's `mcpServers` entry, and sends each packet in [docs/examples/claim-decisions](../claim-decisions/) to the keyless `decide_claim` tool. Every answer must match `crossvet claim --json` for the same packet.

`crossvet route` only explains a choice. The demo sets two placeholder keys so that OpenAI and Anthropic models count as available to the rules; nothing is sent with them, and any real keys in your environment are left out.

## Recorded run, 2026-12-18

Crossvet 1.0.1 at `a83832f` (main), router-core `c3be611` (`dist/index.js` SHA-256 `6a25d3ef…afcaf`), Node 22, Linux. **17 of 17 checks passed**, no model called.

```
== 1. router-core as Crossvet's opt-in ranker
  Request: Write a Python function parse_listing(s) that turns '2021 Toyota Tacoma SR5 - 34,210 mi - $31,995' into a dict
    Crossvet's order:   anthropic:claude-opus-5-5 > openai:gpt-6.1-sol
    with router-core:   anthropic:claude-opus-5-5 > openai:gpt-6.1-sol   (same order)

  Request: Sarasota Ford is at 707 S Washington Blvd., Sarasota, FL 34236. What is its ZIP code? Number only.
    Crossvet's order:   anthropic:claude-haiku-5-5 > openai:gpt-6-luna > anthropic:claude-sonnet-5-5
    with router-core:   openai:gpt-6-luna > anthropic:claude-haiku-5-5 > anthropic:claude-sonnet-5-5   (reordered)

  Request: Summarize this dealer review in one sentence: great service, slow paperwork.
    Crossvet's order:   openai:gpt-6.1-sol > anthropic:claude-opus-5-5
    with router-core:   openai:gpt-6.1-sol > anthropic:claude-opus-5-5   (same order)

  A changed router-core build: anthropic:claude-haiku-5-5 answers. ... the ordering source failed
  (RankerUnavailable), so Crossvet's own order is kept. ...
  A private request with the ranker on: crossvet: this request looks private ([private]), and no private
  model is set, so it was not sent anywhere. ...

== 2. Crossvet as T3 Code starts it: an MCP server over stdio, command `crossvet`, args ["mcp"]
  17 tools listed
  already-accurate.json        no_change (page_already_matches)
  broad-saturday-claim.json    review_claim (claim_broader_than_passage)
  stale-evidence.json          recheck_source (source_stale)
  supported-edit.json          propose_update (supported)
  unavailable-source.json      recheck_source (source_unavailable)
  wrong-market.json            review_claim (market_mismatch)
  wrong-target.json            review_claim (target_mismatch)

17 of 17 checks passed
```

Shortened: the PASS lines, the line naming the router-core build, and the full text of the two refusal messages are left out. Each MCP answer matched the CLI.

Run again on 2026-12-23 with the 1.0.3 code and the same router-core commit: 17 of 17.

Two more checks on 2026-12-18:

- **The T3 Code fork's own test.** On branch [`crossvet-mcp-example`](https://github.com/j-zulick/t3code/tree/crossvet-mcp-example) (`3d6417e2`), `vp test run src/mcp/AgentMcpServers.test.ts` in `apps/server` passed 4 of 4 tests, including the one showing that T3 Code brings Crossvet's keyless `crossvet mcp` entry across from Claude's config unchanged.
- **The ranker tests against the real router-core.** With `CROSSVET_BLOCKRUN_DIST` pointing at the pinned build, `uv run pytest tests/unit/test_blockrun.py` passed 48 of 48. Without it, CI skips the one test that needs the real build.

## What this doesn't show

- The T3 Code desktop app itself. It was checked by hand on 2026-12-08 (T3 Code 0.1.15, Codex agent): T3 started Crossvet from the settings entry and its `decide_claim` answers matched the CLI ([integrations/t3](../../../integrations/t3/README.md)).
- Whether router-core's order is better for your work. The demo shows only what the ranker is allowed to do, not that its choices are better; `crossvet report` and the scores show that from your own use.
