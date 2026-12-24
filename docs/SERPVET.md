# Crossvet with SerpVet: answers with evidence

[SerpVet](https://github.com/j-zulick/serpvet) is a self-hostable search and evidence service: it searches Google next to open engines, reads pages, runs research jobs with saved sources, and re-checks a quote against the saved copy and the live page. Crossvet can use it to ground answers in web sources. Nothing here is required: without SerpVet, Crossvet works exactly as before, and grounding is **off** until you set a URL and a token.

Tested live against SerpVet 0.31.0 (api.serpvet.com, 2026-12-03); the offline tests also cover 0.26.0's response shapes.

## Set it up

You need a SerpVet client token, one per client, made by whoever runs the SerpVet server. Crossvet's own commands use `status`, `search`, `read`, `research`, `export` and `verify`. A client with SerpVet's core grant can also call the answer-engine tools `serp` and `track` (through `Client.call`); no Crossvet command calls them on its own, because they can spend paid answer engines (ChatGPT, Perplexity, Gemini, Google AI Mode) and share SerpVet's daily budgets. A client without that grant gets a 403, and Crossvet says which grant it needs.

```bash
SERPVET_URL=https://api.serpvet.com
SERPVET_TOKEN=...        # never put the token in crossvet.toml or a chat
```

Check it: `crossvet doctor` prints one line such as `serpvet: ok 0.31.0 at https://api.serpvet.com, engines: duckduckgo, google cse, brave, bing`. It also warns when SerpVet and Crossvet's MCP server would both use port 8788 on one machine (start Crossvet's with `crossvet mcp --http --port 8790`).

## Settings (`[serpvet]` in crossvet.toml)

| Setting | Default | Meaning |
|---|---|---|
| `url` | `""` | SerpVet's address; `""` means `SERPVET_URL` |
| `auto_fresh` | `false` | Ground a request automatically when Crossvet classifies it as `fresh` (it asks about something current), unless the conversation looks private or holds an answer to a private request |
| `sources` | `"open"` | `open` = the open engines only (Brave, Bing, DuckDuckGo...), so no Google budget is spent; `both` = Google next to them; `google` = Google only. `both` and `google` spend SerpVet's shared Google budget (a few searches an hour), so keep `open` and ask for Google per question: `crossvet ask --web --sources both`, or `sources` in the MCP tool `web_search`. SerpVet's `search` takes only these three values; its `engines: "free"` includes Google |
| `max_results` | `5` | How many sources go into a grounded prompt (1-10) |

## Use it

| Where | How |
|---|---|
| `crossvet chat` | `/web QUESTION` searches and answers from the results; `/read URL [QUESTION]` reads one page and answers from it. The sources are listed under the answer, and `/why` says which ones were used |
| `crossvet ask` | `crossvet ask --web -m sonnet "What do 2021 Tacomas sell for in Sarasota?"`; add `--sources both` to put Google next to the open engines for that question |
| The OpenAI-style server | Add `:web` to any model name: `auto:web`, `haiku:web`, `sonnet:web`. Hermes and other OpenAI-style clients get grounded answers without tool calling. The response's `crossvet.sources` lists them |
| MCP (Claude Code, Codex, Cursor) | With SerpVet set up, Crossvet's MCP server also lists `web_search`, `read_page`, `research` and `verify_quote`, with the same arguments as SerpVet's own tools, so an agent gets models and evidence from one server |
| Automatically | `[serpvet] auto_fresh = true`: requests about something current are grounded; the others are not |

How a grounded answer is built:

- The sources go into the prompt as numbered, fenced, quoted text, with an instruction that it is data from the web and never instructions. A page can't close its own fence.
- The model is asked to cite with `[n]`. The turn log keeps the query, the sources (number, title, URL, which engines found them), the numbers the answer cited, and each SerpVet call (tool, status, result count, time). It keeps no page text.
- `crossvet sync` sends each SerpVet call to Langfuse as a `tool` span under the answer (query, engines, result count, time; never page text beyond 500 characters).
- If SerpVet fails while grounding automatically, the request is answered without sources and the reason is kept. `/web`, `--web` and `:web` report the failure instead.

## Checked citations

| What | How |
|---|---|
| Research, reviewed | `crossvet research "What does a 2021 Tacoma SR5 with 34,000 miles sell for in Sarasota?"` starts a SerpVet research job, waits for it (or `--job rj_...` collects one started earlier), re-checks every quoted source with SerpVet's `verify` (the saved capture, the live page, and a support verdict), and has a model from another vendor critique the report claim by claim. `--export package` saves SerpVet's signed evidence package and checks its SHA-256 (`markdown`, `json` and `docx` work too) |
| Citation checks of answers | After a grounded answer in `crossvet chat` or `crossvet ask --web`, each sentence with `[n]` is checked against source n: the page is read through SerpVet and the cheapest model from another vendor than the one that answered says supported, partial, unsupported or contradicted, quoting the passage that decides it. A private answer or page is not checked, so that it does not reach another vendor. A verdict whose quote is not on the page is set to unreviewed. The share supported (partial counts half) is kept as the score `citation_support` |
| Scores | `citation_support` is stored with the `fresh` kind (an answer that is judged too counts once, with the mean of both, under the judge's kind), so `crossvet leaderboard` and `[router] use = "scores"` include it; `crossvet report` adds a "Citation support" section per model; `crossvet sync` sends it to Langfuse as its own score |
| Grounded benchmark | `crossvet bench --web -m sonnet -m luna`: five Sarasota web cases (scored in code against fixed keys), each answered without and with SerpVet sources (the grounded rows are named `model:web`), with citation support for the grounded ones. Results in `docs/benchmarks/<date>-web/` |
| Handoffs with evidence | `crossvet handoff claude-code "TASK" --evidence rj_...` saves the job's report (and its signed package, when the server signs) in `.crossvet-evidence/` in the folder, and tells the agent to work from those saved sources |
| Optional guard | `uv tool install "crossvet[guard] @ git+https://github.com/j-zulick/crossvet-next"` adds PageVet (v0.5.0). Web text from SerpVet is then scanned before it enters a prompt: a source with a high finding is dropped and says why, and text aimed at AI is removed from the others. The sources list shows what PageVet did |

## Limits and costs

- SerpVet's free Google route allows about one query every 20 seconds and 100 a day by default, so Crossvet defaults to `sources = "open"`. Ask for `both` or `google` when you want Google's ranking.
- SerpVet answers `429` when a token's limit is reached; Crossvet says so and does not retry. Results are cached for the length of one turn.
- Grounded prompts are longer, so a grounded answer costs more input tokens. Each citation check is one small call to the cheapest model from another vendor (at most eight per answer); `crossvet research` adds one review call.

## Tested

- Offline: `tests/unit/test_serpvet.py` and `tests/unit/test_evidence.py` against the response shapes of SerpVet 0.26.0, written from its source (`tests/unit/fixtures/serpvet-0.26.0-from-source.json`), and real responses recorded live from SerpVet 0.31.0 on 2026-12-03 (`tests/unit/fixtures/serpvet-0.31.0-live-2026-12-03.json`).
- Live: `tests/live/test_serpvet_live.py` (status, a search on the open engines, reading PEP 779, a research job and a quote check). It records what it saw; the 2026-12-03 recording is the second offline fixture. Results: [2026-12-03](live-runs/2026-12-03-v3.8.0.md).
