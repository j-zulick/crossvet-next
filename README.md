# Crossvet

**Is a second model worth it? Crossvet shows what each answer cost and stops a call that would go over your cap.** Talk to Claude, ChatGPT, Gemini, Grok or a model on your own machine in one conversation, from the chat you already use: a terminal, Hermes, Cursor, Claude Code or Codex. Switch models mid-conversation without losing the thread. Every answer names its model and its cost, or `price unknown` when there is no price.

[![CI](https://github.com/j-zulick/crossvet-next/actions/workflows/ci.yml/badge.svg)](https://github.com/j-zulick/crossvet-next/actions/workflows/ci.yml)
[![CodeQL](https://github.com/j-zulick/crossvet-next/actions/workflows/codeql.yml/badge.svg)](https://github.com/j-zulick/crossvet-next/actions/workflows/codeql.yml)
[![Release](https://img.shields.io/github/v/release/j-zulick/crossvet-next)](https://github.com/j-zulick/crossvet-next/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

## Who it is for

You already pay for more than one model vendor, and when you want a second opinion you copy the conversation from one vendor's chat into another's by hand. Crossvet keeps one thread: switch the model with `/model NAME` and the next vendor's model answers with the whole conversation, while each answer names its model and shows the cost when available. No keys yet? `crossvet demo` replays the recorded run below offline, with no keys and nothing billed, and checks that the second model received the first model's answer, that both answers are priced, and that the spend cap stops a call before it is made.

## One conversation, two vendors

Start with Claude, switch to an OpenAI model, and the second model answers from the same thread (`crossvet chat`, 2026-11-26, [full run](docs/live-runs/2026-11-26-v3.5.0.md)):

```
you> Write a one-line online listing title for a 2021 Toyota Tacoma SR5, 34,210 miles, $31,995, at Sarasota Ford. Title only.
anthropic:claude-haiku-5-5> 2021 Toyota Tacoma SR5 | 34,210 Miles | $31,995 | Sarasota Ford
you> /model sol
you> Now cut that title to 60 characters or fewer for a text message. Title only.
openai:gpt-6.1-sol> 2021 Toyota Tacoma SR5 | 34,210 mi | $31,995 | Sarasota Ford
you> /model auto
you> How many characters is your last title? Number only.
auto> 60
[anthropic:claude-opus-5-5 · 189 in / 195 out · $0.0047 · 1.9 s · auto: strong slot, /why explains]
you> /cost
  total $0.0063 (Opus $0.0047, Sol $0.0016, Haiku under $0.0001)
```

Shortened: the typed lines sit next to the answers and the `/cost` table is summed up in one line; the [run](docs/live-runs/2026-11-26-v3.5.0.md) has the output exactly as printed. The tasks come from used-car dealer work in Sarasota, Florida.

## Quick start

```bash
uv tool install "git+https://github.com/j-zulick/crossvet-next@v1.1.0"
crossvet --version      # crossvet 1.1.0
crossvet demo           # offline, no keys: 10 passing checks
crossvet claim --schema # the claim input schema
```

Seeing 3.11.0 instead? See [Setup](docs/SETUP.md#install); 1.0.x is a rebuilt line that came after 3.11.0 but has a lower number ([why](docs/SETUP.md#version-numbers)). Try a saved evidence packet with the [claim examples](docs/CLAIM-DECISIONS.md#try-it), or follow the [worked example](docs/CLAIM-DECISIONS.md#worked-example-does-the-saved-passage-support-the-edit): a saved passage holds a broad claim and supports a narrower one. To install the release wheel in its own environment instead, follow [Install the release wheel](docs/SETUP.md#install-the-release-wheel). To go back to 1.0.0, see [Roll back](docs/SETUP.md#roll-back).

### Configure live providers

Create `~/.config/crossvet/.env` and put the keys you have in it, one per line, for example `ANTHROPIC_API_KEY=...` and `OPENAI_API_KEY=...` ([every variable](.env.example)). `crossvet doctor` is the setup check: it calls no model and needs no key, names each key that is set or missing, and shows where your chat history will be kept (one SQLite file on this computer, `~/.local/share/crossvet/chat.db` unless `CROSSVET_DB` says otherwise). One provider is enough to start; two let you switch vendors. More: [docs/SETUP.md](docs/SETUP.md).

The `crossvet demo` in the quick start shows the two-vendor handoff before you add a key. It plays the answers and token counts recorded in the [2026-11-26 run](docs/live-runs/2026-11-26-v3.5.0.md) through Crossvet's own code, labels them as recordings, and ends with ten pass/fail checks (handoff, prices including a tiny positive, a true zero and an unknown price, and the spend cap). It makes no network call and writes nothing to your history.

### Your first two-model chat

1. `crossvet models` lists the models your keys can call and their short names (`haiku`, `sonnet`, `opus`, `sol`, `luna`, ...).
2. `crossvet chat --model haiku` starts a conversation with the first model. Ask something.
3. `/model sol` switches to a model from another vendor. Ask a follow-up that needs the first answer; the new model sees the whole thread.
4. `/cost` lists both calls with their price.

If a step fails, `crossvet doctor` says what is missing (a key, a model no key can reach, a model without a price).

## Use it from the chat you already have

| Your chat | Connect once | Pick the model |
|---|---|---|
| A terminal | Nothing: `crossvet chat --model opus` or `crossvet ask -m sol "..."` | `/model NAME` |
| **Hermes**, or any app that takes an OpenAI-style URL | `crossvet start` (keep it running), then a custom provider at `http://127.0.0.1:8787/v1` | The app's model menu (Crossvet lists your models at `/v1/models`), or type `/model NAME` |
| **Claude Code** | `claude mcp add --scope user crossvet -- crossvet mcp` | Ask it to use `ask_model` with the model you want |
| **Codex** | `codex mcp add crossvet -- crossvet mcp` | The same |
| **Cursor** | `crossvet start --no-serve` prints the `~/.cursor/mcp.json` entry | The same |
| **T3 Code** | `crossvet start --no-serve` prints the `~/.t3/userdata/settings.json` entry ([guide](integrations/t3/README.md), verified on T3 Code 0.1.15) | The same |

A model is named `provider:model` (`anthropic:claude-opus-5-5`, `openai:gpt-6.1-sol`, `google:...`, `xai:...`, `openrouter:vendor/model`, `ollama:...`) or by a short name you set. A request that names no model goes to your `default_model`. In any of these chats, typed as a whole message: `/model NAME`, `/models`, `/cost`.

To keep the server running, `crossvet service install` starts it at login (launchd on macOS, systemd on Linux); on a server, use the `Dockerfile` and `compose.yaml` ([docs/DEPLOY.md](docs/DEPLOY.md)).

## Built with two forks: T3 Code and BlockRun's router-core

Two things come from open-source projects instead of being rebuilt here: a desktop app, and a second way to rank models. Both projects are kept as forks on this account:

- **[T3 Code](https://github.com/pingdotgg/t3code), a desktop app for coding agents** ([unofficial fork](https://github.com/j-zulick/t3code)). T3 Code starts `crossvet mcp` from its settings, so you use Crossvet's tools inside it. One settings entry is all it takes, in the official app too: [set it up](integrations/t3/README.md).
- **[BlockRun's router-core](https://github.com/BlockRunAI/router-core), a model router** ([fork](https://github.com/j-zulick/router-core)). Turn it on, and it may reorder the models Crossvet's own rules chose for `auto`; it can't add one. Crossvet accepts only one pinned build of it, which runs on your computer with no key and no charge, and is off by default: [turn it on](docs/BLOCKRUN.md).

See router-core rank models, and Crossvet started the way T3 Code starts it, with no key and no model call. You need git, [uv](https://docs.astral.sh/uv/) and Node 20.19 or later:

```bash
git clone https://github.com/j-zulick/crossvet-next.git && cd crossvet-next
uv sync
uv run python docs/examples/two-forks/demo_forks.py   # 17 passing checks
```

[What the demo shows, and a recorded run](docs/examples/two-forks/README.md). Credits and licenses: [NOTICES.md](NOTICES.md).

## What you can count on

- **A named model is never switched.** No routing, no fallback, no silent retries for it. If a call fails, the error names the model and you pick another.
- **Costs are visible and capped.** When pricing is available, Crossvet uses the vendor's list price or OpenRouter's reported cost. Otherwise, the answer shows `price unknown`. A daily cap and a per-call worst-case cap stop a call before it is made. A provider that rejects your key or reports a billing problem is not called again until restart.
- **Agents keep their tools.** Hermes and other agents send tools and tool results, and Crossvet passes them to the model, streamed when the app streams. A request field a vendor has no place for is reported, never dropped silently.
- **One local log.** Every question and answer from every app goes to one append-only SQLite file on your computer. `crossvet log`, `export`, `backup` and `restore` work on it; `crossvet sync` copies it to Langfuse if you use it.

## When you want more: routing and evaluation

Everything below is opt-in and uses the same install, keys and log. Name `auto` (or a slot such as `crossvet/strong`, or a goal such as `crossvet/cheapest`) instead of a model, and Crossvet chooses one, says why with `/why`, and tries the next model only when an answer fails a check. Have a model from another vendor review your code change and see only the findings that match the diff. Turn on a judge to score a sample of your real answers, and let `auto` route to the cheapest model that is good enough for each kind of task.

```
$ crossvet review --author sol --reviewer sonnet --task "Accept the bearer token from the Authorization header." < token-check.diff
anthropic:claude-sonnet-5-5 reviewed the change by openai:gpt-6.1-sol: 1 finding(s) kept ($0.0044).
  src/crossvet/server.py:144 [blocker] The `or bool(sent)` short-circuit authorizes any request that sends a non-empty
  Authorization value, whatever the token, so authentication is bypassed.
```

The guide, with real runs and benchmark results: [Routing and evaluation](docs/ROUTING-AND-EVALUATION.md).

## Optional: answers with web evidence (SerpVet)

With [SerpVet](https://github.com/j-zulick/serpvet) set up (`SERPVET_URL`, `SERPVET_TOKEN`), `/web QUESTION` and `/read URL` in `crossvet chat`, `crossvet ask --web` and the model suffix `:web` (`auto:web`, `sonnet:web`) put numbered web sources in the prompt as quoted, untrusted text and list them under the answer; agents get `web_search`, `read_page`, `research` and `verify_quote` over MCP. Off by default; nothing else changes. [docs/SERPVET.md](docs/SERPVET.md)

## Tested with real API calls

`tests/live/` calls the real APIs (`CROSSVET_LIVE=1 uv run pytest tests/live`). The [run of 2026-12-03](docs/live-runs/2026-12-03-v3.9.0.md) on 3.9.0 passed all 36 checks with OpenAI, Anthropic, Google and Langfuse keys and a SerpVet token, for **$0.075**: the 3.7.0 checks, Gemini 3.7 Flash, and four checks against a real SerpVet (status, an open-engine search, reading a page, a research job with a quote check). The first [grounded benchmark](docs/benchmarks/2026-12-03-web/README.md) is in the same run. For the one-chat path:

- each of ten models answered when named; through the server, `/model` switched vendors mid-conversation, the answer streamed, and `/cost` showed both;
- agents' tool calls round-tripped (call `lookup_vin`, send the result, get the price) with Claude Sonnet, GPT-6.1 Sol and GPT-6 Luna, including streamed loops with two tool calls at once;
- `crossvet serve`, started as its own process, answered `/health` and an HTTP request;
- a per-call cap and a rejected key stopped calls before they were made; the MCP server listed its 16 tools and answered.

The checks for routing, review and scoring in the same run are listed in the [guide](docs/ROUTING-AND-EVALUATION.md#tested-with-real-api-calls). Not tested live yet: the Hermes, Cursor, Claude Code and Codex apps themselves (and the plugin and skills inside them), scoring over weeks of real traffic, a launchd agent loaded on macOS, the container answering a chat with a real key (CI builds it and checks startup, the token and kept history), xAI and local models. Google answered through `crossvet ask`, OpenRouter answered one call, and Hermes chatted through `crossvet serve` ([transcript](docs/live-runs/2026-12-03-hermes.md)). A Codex handoff and a Claude Code handoff each ran in a Herdr terminal and returned the right answer ([Codex run](docs/live-runs/2026-12-04-herdr-handoff.md), [Claude Code run](docs/live-runs/2026-12-09-herdr-claude-code-handoff.md)).

## Project layout

About 9,700 lines of Python in 30 modules, with 759 offline tests (some built from replies recorded from the real APIs) and 36 live ones. Three dependencies (httpx, the MCP Python SDK, python-dotenv); Python 3.11 to 3.15.

| File | What it does |
|---|---|
| `src/crossvet/core.py` | The one path every request takes: resolve or choose, check the caps, call, escalate (auto only), log |
| `src/crossvet/providers.py` | OpenAI, Anthropic, Google, xAI, OpenRouter, Ollama and any OpenAI-compatible server through one function |
| `src/crossvet/relay.py` | Agents' requests with tools: streamed, translated for OpenAI's Responses API, reasoning kept across tool steps |
| `src/crossvet/server.py` | The OpenAI-compatible server for Hermes and other chat apps |
| `src/crossvet/mcp_server.py` | 17 MCP tools: `list_models`, `ask_model`, `recent_turns`, `ask`, `explain_route`, `compare_models`, `challenge`, `review_diff`, `leaderboard`, `rate_answer`, `decide_claim`, notes and handoffs (plus four web tools when SerpVet is set up) |
| `src/crossvet/routing.py`, `classify.py`, `limits.py`, `learned.py` | `auto`: private requests, inputs, the kind of task, slots, goals, what a model can take, the ladder, the router learned from your ratings, and the explanation |
| `src/crossvet/review.py`, `review_bench.py` | Second-vendor review with findings checked against the diff, fix rounds, decision records; the review benchmarks |
| `src/crossvet/score.py` | The opt-in judge, shadow answers, calibration against your ratings, the leaderboard |
| `src/crossvet/multi.py`, `bench.py`, `tuning.py` | Compare, challenge, blind replay, the routers compared on your own questions; the Sarasota benchmark; route proposals from ratings |
| `src/crossvet/lab.py`, `store.py`, `care.py`, `langfuse.py`, `handoff.py` | The lab file and the log; report, dashboard, export, backup; Langfuse sync; Claude Code and Codex handoffs (inside Crossvet or in a Herdr terminal) |
| `src/crossvet/serpvet.py` | Optional web evidence from SerpVet: search, read, research, quote checks, grounded prompts |
| `src/crossvet/service.py`, `Dockerfile`, `compose.yaml` | The server at login (launchd, systemd) with an optional weekly job; a container for a server |
| `src/crossvet/recorded.py` | `crossvet demo`: the recorded two-vendor chat, replayed offline with its checks |
| `src/crossvet/config.py`, `cli.py` | Settings (names, slots, routes, prices, limits); the `crossvet` command |
| `integrations/` | The Claude Code plugin, skills for Codex and Hermes, and the weekly job for n8n and Windmill |

## Documentation

[Using Crossvet](docs/CHAT.md) · [Setup](docs/SETUP.md) · [Routing and evaluation](docs/ROUTING-AND-EVALUATION.md) · [Architecture](docs/ARCHITECTURE.md) · [Design decisions](docs/DESIGN-DECISIONS.md) · [Security model](docs/SECURITY-MODEL.md) · [What stays stable](docs/STABILITY.md) · [Running it every day](docs/DEPLOY.md) · [Herdr](docs/HERDR.md) · [SerpVet](docs/SERPVET.md) · [Coming from the earlier crossvet repo](docs/MIGRATING.md) · [Changelog](CHANGELOG.md)

## License

MIT. See [LICENSE](LICENSE) and [NOTICES.md](NOTICES.md).
