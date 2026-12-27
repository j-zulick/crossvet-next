# Changelog

All notable changes to Crossvet. Versions follow [Semantic Versioning](https://semver.org/). Release notes for 1.0.0 and later are in [docs/releases/](docs/releases/); the 3.x history is kept below.

## [Unreleased]

## [1.1.2] - 2026-12-27

### Fixed
- In T3 Code, Claude Code, Codex and other MCP apps, "Use Crossvet to answer: ..." shows Crossvet's whole answer with its last line, which names the model and cost. Before, the app's own agent often shortened it and left that line out. The tools now tell the agent when to show the answer word for word, and that it may use it freely when you asked for something else. The agent still decides, so this makes it likely, not certain.
- An address in `OLLAMA_BASE_URL` or `LOCAL_BASE_URL` that cannot be read, such as one with letters as its port, gives a message that names the setting. Before, the command line stopped with a traceback, the MCP tools returned only "Error executing tool" and the server answered with status 500. `auto` moves on to the next model.
- The message for Ollama that is not running shows port 0 as 0, not 80.

### Unchanged
- The MCP tools' names and inputs, the text they return (except the two address messages above), settings and history files.

## [1.1.1] - 2026-12-27

### Fixed
- When Ollama is not running, Crossvet says so and what to do: "cannot connect to Ollama at localhost:11434: check that Ollama is running there (on a Mac, open the Ollama app), then ask again". Before, it said only "ConnectError calling localhost". The address is the one you use (`OLLAMA_BASE_URL`).

### Unchanged
- `auto` still tries the next model when Ollama does not answer. Other connection errors, settings and history files are as in 1.1.0.

## [1.1.0] - 2026-12-25

### Fixed
- `auto` recognizes GitHub, Slack and Google API tokens, and the phrase "attorney-client", as private. The first versions in the [earlier repository](https://github.com/j-zulick/crossvet) recognized all but the Google one; the 2.0 rewrite left them out, so such a request could go to a cloud model. **A question that only mentions attorney-client privilege is now treated as private too**, as one with "confidential" already was: it goes to your `private` slot, or is refused when you have none.
- `auto` skips a model that could cost more than `[limits] max_usd_per_call` when another model on its list fits. Before, the request was refused although a cheaper model could answer it.
- `auto` no longer tries to send a file or audio to a provider that Crossvet cannot send it to.
- When a provider has already refused your account, an app's `auto` request with tools that is not streamed moves on to the next vendor instead of failing. Streamed requests, requests without tools and `crossvet chat` already did.

### Added
- `[capabilities."provider:model"]`: state what a model can take (`context`, `images`, `files`, `audio`, `tools`), and `auto` leaves it out of requests it cannot take, also when the image is in an earlier message. What you do not state changes nothing.
- `[router] plugin`: one place where a router of your own can plug in and suggest another slot or order ([Router plug-ins](https://github.com/j-zulick/crossvet-next/blob/v1.1.0/docs/ROUTER-PLUGIN.md)). Crossvet still decides: a model you name, your caps and private requests are out of its reach, and one that fails or is slow changes nothing. Without a plug-in nothing is different, and there is no new dependency.

### Unchanged
- A model you name yourself is never switched, and the daily and per-call caps still stop a call.
- Commands, tools, the history and lab files, routing from scores and the BlockRun ranker.

## [1.0.13] - 2026-12-25

### Fixed
- `[limits] max_usd_per_day` and `max_usd_per_call` count the higher price that some models have for very long prompts. They counted the normal price at every length, so too little: for Claude Haiku 5.5 above 100,000 input tokens $0.50 / $2.50 per million tokens (input / output) instead of $0.10 / $0.50; for the built-in OpenAI models above 272,000 input tokens twice the input price and one and a half times the output price. The higher price covers the whole request, and cached tokens count toward its length, as the vendors describe. **A long request that was allowed before can now be refused by a cap.**
- `/cost`, the log and the weekly report use the same prices. Answers logged before keep the cost they were logged with.

### Unchanged
- `crossvet models`, `crossvet/cheapest` and `crossvet/best` go by the normal price. A price you set under `[prices]` counts at every length.
- The size of a request is estimated before the call (4 characters per token), so just above such a length the per-call cap may still take the normal price; the daily cap counts the tokens the provider reports.

### Docs
- Counts brought up to date: 635 offline tests.

## [1.0.12] - 2026-12-25

### Fixed
- The built-in price of `google:gemini-3.7-flash` changes by itself on 1 January 2027, from Google's introductory $0.75 / $3.75 per million tokens (input / output) to $1.50 / $7.50. Without this, `[limits] max_usd_per_day` and `max_usd_per_call` would count half of the real cost from that day. A running server switches without a restart, and answers logged before keep their cost.
- Google names the day but not the time zone, so the change counts from midnight UTC (31 December, 7 PM in New York). For some hours the caps can count too much in the US, not too little.
- The weekly report compares each answer with the strongest model at the price of that answer's own time.

### Docs
- Built-in prices checked again on 2026-12-25 against the vendors' pages: no other one has an end date.
- Counts brought up to date: 616 offline tests.

## [1.0.11] - 2026-12-24

### Fixed
- `crossvet score shadow` tries the unanswered question that has waited longest first. It went by the number of failed tries, so after many failed runs an older question could wait behind newer ones that never get an answer.
- `crossvet score shadow` is fast with a very long conversation from before 1.0.9 when the `private` slot is set.

### Docs
- Counts brought up to date: 601 offline tests.

## [1.0.10] - 2026-12-24

### Fixed
- `crossvet score shadow` no longer lets questions that the shadow model does not answer hold up the others. They came first at every run and used up `--limit`; now they stay open and go behind the rest, and the summary says how many there were and why.
- `crossvet score shadow` looks at every judged question that is still open. It looked at the newest ones only (ten times `--limit`), so with the default `shadow_sample` it could find nothing to do while older questions were left. **It can therefore ask more than before**: up to `--limit` questions a run, within the same daily caps.
- `crossvet score shadow` stops at a daily cap and says which one. It went on through the other questions, or ended without a reason. It also says when the shadow model cannot be called (its key is not set, or the vendor refused the account).
- In the weekly report, the leaderboard and `tune auto`, an answer with a judge's score and a citation score counts in one period only, that of its first score. It could count in two weeks when the scores fell in different weeks.
- `crossvet score shadow` names the judge that cannot be called and why (its key is not set, or the vendor refused the account). It said to set `[score] judge`, also when one was set.

### Docs
- Counts brought up to date: 600 offline tests.

## [1.0.9] - 2026-12-24

### Security
- With `[serpvet] auto_fresh` on, a request whose other fields hold something private (an agent's `metadata`, `user` or `prediction`) is no longer searched for on the web automatically. The search sent only the question, never the field, but it went out also when `auto` then refused the request.
- With `[score] enabled`, an answer to a request that holds an earlier answer you got by naming a model of the `private` slot (`ollama:...`) is no longer judged, shadowed or sent to the automatic citation check. Answers logged by an earlier version do not say what they were given, so there any answer after such a one in the conversation is left out. 1.0.8 did this only when you named the slot itself (`crossvet/private`). `auto` may still choose any model after an answer you got by naming a model; name `crossvet/private` to keep a conversation there.

### Fixed
- An answer whose citations were checked is judged like any other. It was skipped, because its citation score was taken for a judge's score; `crossvet score shadow` and `calibrate` took it for one too. On the leaderboard, in the weekly report and in `tune auto` it still counts once, with the mean of both scores, under the judge's kind of task.
- Citation checks, research reviews and replies that are only tool calls are no longer judged as if they were answers. They cost judge calls and could pull down a model's score. `crossvet replay` leaves out the first two as well.
- A shadow answer that gets no score is kept without one. It was asked for and paid for again at every `crossvet score shadow`, and its cost did not count toward `[score] max_usd_per_day`. A run now stops when the judge cannot be reached, and asks for at most `--limit` shadow answers.
- `crossvet score shadow` asks nothing when no judge from another vendor is in reach. It used to let your default model judge, also when that was the same vendor.
- `crossvet service install` sets up the `crossvet` you ran. With two versions installed, it set up whichever came first on the `PATH`, so a new version could start the old one at login. On Linux, a server that is already running keeps its version until you restart it ([after an upgrade](docs/DEPLOY.md#after-an-upgrade-which-version-is-running)).
- `crossvet service install` exits with 1 and says so when launchd or systemd could not start the service. It exited with 0 and told you to point your apps at it. On macOS it tries a second time first, because an older copy may still be stopping.
- `python -m crossvet.cli service install` finds the command that belongs to the package it runs, also after `pip install --user`, and no longer fails when Python does not know its own path.

### Docs
- Counts brought up to date: 586 offline tests.

## [1.0.8] - 2026-12-24

### Security
- A short answer to a private request (under 20 characters, such as "Offer Dana 31k") is recognized on a later turn also when the app sends its question back in other words. 1.0.7 needed the same question. Only stock replies such as "OK", "No" or a single emoji still need it, because any conversation may hold them.
- A tool call made for a private request is recognized also when it has no id, or comes back without its id or in the older `function_call` form: by its name and arguments. 1.0.7 knew it only by its id. A call without arguments still needs its id, and so does one that comes back with another id.

### Docs
- Counts brought up to date: 554 offline tests.

## [1.0.7] - 2026-12-23

### Security
- Each answer's record now says whether anything in its request looked private: an earlier message, a tool result, a web page, another field. With `[score] enabled`, such an answer and its question are never sent to the judge or to a shadow model, whichever model gave the answer, and the automatic citation check skips it. 1.0.6 checked only the last question, its answer and the slot.
- Shadow answers check a question again before they send it, so one that an earlier version judged is not passed on when it is private. A shadow answer that looks private, or that comes from a model in the `private` slot, is not judged.
- With `auto`, an answer to a private request keeps the conversation private while that answer is in what is sent, also after its private source (a web page, an old message) no longer is. 1.0.6 did this in the terminal chat, and only for answers from the `private` slot; now the server does it too, for any model's answer, tool calls and `/retry` included.

### Changed
- Answers logged before 1.0.7 have no such record, so they are no longer judged or shadowed. Scores they already have still count.

### Docs
- Counts brought up to date: 540 offline tests.

## [1.0.6] - 2026-12-23

### Security
- `auto`, and a slot or goal you name (`crossvet/strong`, `crossvet/cheapest`), check the whole conversation for private text before choosing a model. They checked only your latest message, so a key, a card or ID number or "confidential" text from an earlier message, a tool call, a tool result or a web page went to a cloud model with the next harmless question. Such a request now goes to the `private` slot, or is refused when that slot is empty. A model you name yourself is not affected. In web sources, as in an app's own instructions, only keys, card and ID numbers and `[private]` count, because "confidential" is on many public pages. Undo: `[router] private_auto = false` turns the whole check off.
- With `[serpvet] auto_fresh` on, nothing from a conversation that looks private is searched for on the web automatically.
- The automatic citation check no longer sends another vendor a page that holds a key or a card or ID number, an answer that looks private, or an answer from the `private` slot or a model in it. It says the citation was not checked.
- The terminal chat stays on the `private` slot once that slot has answered, until `/new`; a model you name still answers.
- With `[score] enabled`, an answer that looks private, or that came from the `private` slot or a model in it, is never sent to the judge.

### Fixed
- In the terminal chat, a refused private request no longer ends the chat, also after `/retry`.

### Docs
- Counts brought up to date: 530 offline tests.

## [1.0.5] - 2026-12-23

### Fixed
- On Linux, the server that `crossvet service install` sets up starts when the home folder's name ends in a space or a backslash. 1.0.4 fixed the other awkward names, but not these two.

### Docs
- Counts brought up to date: 471 offline tests.

### Changed
- The release workflow starts on every push to main and does nothing when the version is already released, so a fix for a version whose tests failed releases it. It also says why it refuses a tag, and for a release published by hand, a re-run can attach files that are still missing.

## [1.0.4] - 2026-12-23

### Fixed
- `crossvet service install` works when the home folder or the folder `crossvet` is installed in has a space, quotes, a backslash, `%`, `$` or `;` in its name. On Linux the server did not start for some of these names, and on Linux and macOS the weekly job failed or lost its report. Ordinary folder names were not affected. If yours is one of these, run `crossvet service install` again after upgrading, with the options you used before (`--weekly`, `--port`).

### Changed
- The release workflow tests and builds a version before it creates the public release, and creates it with the wheel and source archive attached. It used to create the release first, so a failed test would have left a public release without files. That never happened.
- On Linux, `crossvet.service` starts the server through `/bin/sh -c "exec ..."`, because systemd refuses a program path with quotes or a backslash in it. The shell is replaced by Crossvet, so systemd still watches the server itself.

### Docs
- Counts brought up to date: 466 offline tests.

## [1.0.3] - 2026-12-23

### Fixed
- On Linux, the job that `crossvet service install --weekly` adds now runs. systemd refused its file because the `%` in `date +%F` was not escaped, while the install said "ok", so no weekly report was ever written. If you installed it with 1.0.2 or earlier, run `crossvet service install --weekly` again after upgrading, with the same `--port` if you set one. macOS was not affected.
- `crossvet restore --help` says that a restore replaces notes, ratings and the other lab records as well as turns.

### Added
- `crossvet start` also prints the settings entry for T3 Code, with the full path to `crossvet`.

### Docs
- The README explains the two forks, T3 Code and BlockRun's router-core, right after the list of apps, and says what each one does for Crossvet. Counts brought up to date: 448 offline tests.
- docs/DEPLOY.md says how to check which version is running after an upgrade, for the login service and for the container, and what to do when the container's volume has turns but no notes.

## [1.0.2] - 2026-12-22

### Fixed
- The container keeps its log, notes and ratings in the `/data` volume when `.env` is copied from `.env.example`, as docs/DEPLOY.md says to. The empty `CROSSVET_DB=` line in that file overrode the image's own setting, so they went to a folder inside the container and were lost when it was replaced. If you run the container, back up before you rebuild ([docs/DEPLOY.md](docs/DEPLOY.md#upgrading-a-container-from-101-or-earlier)).
- `crossvet restore` refuses to replace notes, ratings, routes, handoffs, reviews, scores or decisions unless you add `--force`. It only checked the log for turns, so with notes and no turns it replaced them without asking.
- When git fails, the two-forks demo prints the one line that says why, not all of git's output.
- The two-forks demo no longer changes a router-core checkout passed with `--router-core`: it copies it into its temporary folder and switches the copy to the pinned commit. It used to leave that checkout on a detached `c3be611`.
- A `--router-core` folder that is missing or not a git checkout ends the demo with one line naming it and exit 1, not a traceback.

### Added
- CI builds the container and checks it (`tests/container/smoke.sh`): no start without a token, a non-root user, requests refused without the token, and notes kept when the container is replaced. It had never been built in CI.

### Docs
- docs/ROUTING-AND-EVALUATION.md no longer lists handoffs as untested: a Codex and a Claude Code handoff have each run live.
- The README and the two-forks guide say the demo runs from a clone of this repository. Counts brought up to date: 443 offline tests, 17 MCP tools, Python 3.11 to 3.15 (also in the package classifiers, as CI tests). The migration guide says this repository continues the earlier one.
- [docs/examples/two-forks](docs/examples/two-forks/README.md): one keyless command shows Crossvet with its two forks. router-core, as the opt-in ranker, reorders Crossvet's ladder without adding to it; a changed build is refused; a private request never reaches it. Crossvet started the way T3 Code starts it answers `decide_claim` for every example packet exactly as the CLI does. Recorded run of 2026-12-18: 17 of 17 checks.

## [1.0.1] - 2026-12-10

### Added
- `crossvet report` shows four numbers per model, computed from each answer's stored time: median seconds, median seconds to the first streamed piece, output characters per second, and cost per 1,000 output characters. A number with nothing to compute it from is left blank, never shown as 0.
- Each answer's log entry records the seconds to the first streamed piece (`first_piece_seconds`), for direct and relayed requests. An answer that arrived in one piece has none, and the median leaves it out.

### Fixed
- `crossvet handoff <agent> <task>` now exits 1 when the handoff it waited for did not finish cleanly (failed, timed out, stopped or lost, or a Herdr handoff still running when the wait ends). It used to exit 0 whatever happened, so a script could not tell a failed handoff from a good one. `handoff status`, `result` and `stop` still exit 0.

### Changed
- Requests through OpenRouter name this repository (`j-zulick/crossvet-next`) in the `HTTP-Referer` header instead of the earlier one.
- The optional `crossvet[guard]` extra installs PageVet 1.0.5 (was 1.0.4); the guard tests pass against it.
- The Claude Code plugin's `plugin.json` carries the package version, 1.0.1 (it still said 3.10.1). A test keeps the two the same.

### Docs
- The 1.0.0 entry carries its release date; it was released on 2026-12-08.
- Rolling back goes to the previous release of this repository, 1.0.0 (`@v1.0.0`), which anyone can install. 3.11.1, from the earlier public 3.x repository `j-zulick/crossvet`, is kept as a second fallback. It has the per-call cap fix; 3.11.0 does not.
- `integrations/t3/README.md` shows the settings entry T3 Code 0.1.15 was verified with (`enabled` and a stdio `transport`), records the T3 run that rolled back to 3.11.1 and then restored 1.0.0, and credits T3 Code and the fork.
- docs/CLAIM-DECISIONS.md has a worked example: a saved passage holds a broad claim and supports a narrower one, reproduced with the CLI or in T3.
- NOTICES.md credits T3 Code (used through the official app over MCP; no T3 Code code is included) and BlockRun's router-core (pinned, opt-in), and says this repository does not carry the Open Deep Research history.
- docs/BLOCKRUN.md clones router-core from the fork `j-zulick/router-core` at the same pinned commit (upstream works the same); the T3 guide and NOTICES.md link the `j-zulick/t3code` fork and its `crossvet-mcp-example` test branch.
- docs/HERDR.md and a new live-run page record a Claude Code handoff in a Herdr terminal (2026-12-09); the 2026-12-04 Codex page records the output SHA-256.
- docs/benchmarks/README.md lists the six published benchmark runs with their code, headline result, cost and change from the run before.
- The 1.0.0 release notes in `docs/releases/` no longer link to the earlier repository's pages; its 3.11.1 install is labeled a second fallback from the earlier public repository.
- The install commands target v1.0.1.
- The 3.x release notes are no longer in `docs/releases/`; this changelog keeps the 3.x history. The 3.6.2 live-run page describes its install as history instead of giving a command.

## [1.0.0] - 2026-12-08

A rebuilt line that follows 3.11.0 in time but sorts lower than it ([docs/SETUP.md#version-numbers](docs/SETUP.md#version-numbers)). Everything in 3.11.0 is here.

### Added
- Opt-in BlockRun ranker (`[router] ranker = "blockrun"`): BlockRun's router-core, pinned at `c3be6113`, may reorder the models Crossvet's own rules chose for `auto`. It sees only that ladder; anything it proposes outside it is dropped; if it is missing, fails, times out or returns junk, Crossvet's order is kept; under a per-call cap it may not move a model with no price, or one above the cap, ahead of where Crossvet put it; and the pre-dispatch gate checks again. A model you name, a request with no eligible model and `crossvet claim` never reach it. Native routing stays the default, and removing the setting rolls back. Needs Node and a local copy of router-core; no network, key or cost. See [docs/BLOCKRUN.md](docs/BLOCKRUN.md).

### Changed
- The MCP server's instructions name `decide_claim`.
- The install commands in the README, setup and migration guides target v1.0.0.

### Fixed
- The per-call cap prices the output limit a relayed request actually carries. An agent request through the API's relay keeps its own `max_tokens` or `max_completion_tokens` (the larger, if both are set). The cap counted `[limits] max_output_tokens` instead, so a request asking for more output could go to a model above the cap. Dispatch, the ranker check and the pre-dispatch gate now all price the same limit, and the request is sent with exactly that limit: a null, zero or non-numeric value is replaced by `[limits] max_output_tokens` instead of being forwarded with no bound. This also affected 3.11.0's relay.

## [3.11.0] - 2026-12-07

### Added
- `crossvet claim`: a keyless decision on whether a search claim warrants a page change (`no_change`, `recheck_source`, `review_claim` or `propose_update`), with a reason and the evidence. The MCP tool `decide_claim` returns the same JSON. See [docs/CLAIM-DECISIONS.md](docs/CLAIM-DECISIONS.md).
  A passage or page sentence that has every claim word but adds a negation, adds a number or time, or reverses the claim's numbers or times is held as `review_claim` (`passage_may_contradict_claim`, `page_may_contradict_claim`), never counted as support.
- `integrations/t3/`: the MCP settings entry for T3 Code (untested in T3; the same server was checked over MCP stdio).
- Routing: an optional outside ordering source (`Crossvet.orderer`, for a router-core port) can reorder only the ladder Crossvet's rules built. Its picks outside that ladder are dropped and recorded, and if it fails, Crossvet's own order is kept. A new pre-dispatch gate re-checks the final ladder: every model must be callable, and a private request may only go to the private slot. The rules themselves are unchanged (`routing.by_rules`).

### Fixed
- A priced cost that rounds to $0.0000 (Haiku's $0.0000274 in the demo) now prints `<$0.0001` in answer footers and `/cost`, so it never reads as free. A true zero still prints `$0.0000`, and a model with no price still prints `price unknown`. `crossvet demo` checks all three (10 checks).

### Docs
- The README quick start installs v3.11.0 and runs `crossvet --version`, `crossvet demo` and `crossvet claim --schema` before any provider setup. docs/SETUP.md shows how to check which `crossvet` your shell runs (`type -a crossvet`) and how to install the release wheel in its own environment.
- [docs/live-runs/2026-12-04-herdr-handoff.md](docs/live-runs/2026-12-04-herdr-handoff.md): a real Codex handoff through Crossvet 3.10.0 in a Herdr terminal (read-only sandbox, exit code 0, answer checked), linked from the README and docs/HERDR.md.

## [3.10.1] - 2026-12-04

### Changed
- The optional `crossvet[guard]` extra installs PageVet 1.0.4 (was 0.5.0). PageVet 1.0 keeps the Python `guard()` result Crossvet uses (`allowed`, `text`, `findings`, `removed` by channel); the guard tests pass against it.

## [3.10.0] - 2026-12-04

For an evaluator who already uses two vendors: see the handoff without a key, and know where history goes before the first call.

### Added
- `crossvet demo`: replays the recorded two-vendor chat from the [2026-11-26 run](docs/live-runs/2026-11-26-v3.5.0.md) offline, with no keys, no network and nothing billed. The recorded answers and token counts go through Crossvet's own path (thread, prices, `/cost`, the per-call cap), and seven pass/fail checks confirm that the second model was sent the first model's answer, that each answer names its model and has a price, and that the cap stops an Opus request before any call. The output is labeled as a recording. It writes nothing to your history.
- README "Who it is for": the workflow Crossvet replaces (copying a conversation between vendors' chats by hand) and the reason to switch.
- CONTRIBUTING "Publishing and releasing": the maintainer release steps proposed in #38, kept out of the README.

### Changed
- `crossvet doctor` and `crossvet chat` show where chat history is kept (`chat history: <file>`), and doctor points to `crossvet demo` when no key is set.
- A per-call cap message shows amounts under $0.10 to four decimals, so a $0.0064 estimate no longer prints as "$0.01 … above the $0.01 cap".

## [3.9.0] - 2026-12-03

Answers and research reports with every quote re-checked against its page, a citation score that feeds routing, and a published web benchmark.

### Added
- Checked citations: `crossvet research` (a SerpVet research job, every quote re-checked with `verify`, critiqued by another vendor, `--export package` with its SHA-256 checked); citation checks under grounded answers with the score `citation_support` (leaderboard, routing from scores, `crossvet report`, Langfuse); `crossvet bench --web`; `crossvet handoff ... --evidence rj_...`; the optional `crossvet[guard]` extra, which scans web text with PageVet 0.5.0 before it reaches a model.
- `crossvet research` reads SerpVet 0.31's quote checks, which send `drift` as plain text (`"unchanged"`) where 0.26 sent `{"status": ...}`; found by the live recording.
- [docs/live-runs/2026-12-03-v3.9.0.md](docs/live-runs/2026-12-03-v3.9.0.md): this release's live run (36 of 36, $0.075) and the first grounded benchmark ([docs/benchmarks/2026-12-03-web/](docs/benchmarks/2026-12-03-web/README.md)): both models already knew the five facts, and one grounded answer was wrong but cited.
- [docs/live-runs/2026-12-03-hermes.md](docs/live-runs/2026-12-03-hermes.md): a second Hermes run switches from Gemini 3.7 Flash to GPT-6.1 Sol in one Hermes session with `/model`.

## [3.8.0] - 2026-12-03

Crossvet can answer from the live web through SerpVet, with every page quoted as untrusted text and every call visible in Langfuse.

### Added
- Optional web evidence from SerpVet (`SERPVET_URL`, `SERPVET_TOKEN`, `[serpvet]`; off by default): `/web` and `/read` in `crossvet chat`, `crossvet ask --web`, the model suffix `:web` on the server, `[serpvet] auto_fresh` for requests about something current, the MCP tools `web_search`, `read_page`, `research` and `verify_quote`, a `serpvet:` line in `crossvet doctor`, and SerpVet calls as tool spans in Langfuse. Web text goes into prompts as fenced, quoted, untrusted material. Searches use the open engines unless a request asks for Google (`crossvet ask --web --sources both`). No Crossvet command calls SerpVet's paid answer-engine tools (`serp`, `track`) on its own; a 403 for them says which grant they need. [docs/SERPVET.md](docs/SERPVET.md)
- Built-in model `google:gemini-3.7-flash` ($0.75 / $1M input, $3.75 / $1M output: Google's introductory price to 2026-12-31; it becomes $1.50 / $7.50 on 2027-01-01), called live on 2026-12-02, so spend caps count Gemini calls. Listed only when `GOOGLE_API_KEY` is set; no short name, and slots and the default are unchanged.
- [docs/live-runs/2026-12-03-v3.8.0.md](docs/live-runs/2026-12-03-v3.8.0.md): this release's live run (36 of 36, $0.077, including four checks against SerpVet 0.31.0), recorded as the offline fixture `tests/unit/fixtures/serpvet-0.31.0-live-2026-12-03.json`; [docs/live-runs/2026-12-03-hermes.md](docs/live-runs/2026-12-03-hermes.md): Hermes chatting through `crossvet serve`.
- `crossvet doctor` names SerpVet's engines (and which are cooling down) for SerpVet 0.31's engine records.

### Changed
- httpx 0.29.0 in `uv.lock` (Dependabot #39). The dependency range (`httpx>=0.24.0`) is unchanged.
- Offline tests clear `LANGFUSE_*` and `GEMINI_API_KEY` too, so a shell with a credentials file loaded can't make them talk to a real Langfuse.

## [3.7.0] - 2026-12-03

Handoffs can run in a Herdr terminal you can watch, Crossvet reports its status to the terminal, and the model table is refreshed for December.

### Added
- `[handoff] runner = "herdr"`: a handoff runs in a Herdr terminal (`hc run --bg`) instead of inside Crossvet, so it keeps running when Crossvet restarts, can be watched or taken over, and shows `working` or `blocked`. `[handoff] timeout_seconds` sets the limit (900, as before). `crossvet handoff stop ID` ends a Herdr handoff. The default (`builtin`) is unchanged. The agent is started with its full path and arguments, never through a shell.
- `crossvet chat` and `crossvet ask` report their status to the terminal with OSC 7501: `working` while a model answers, `idle` after it, `blocked` when a spend cap or a refused key stops the call, `error` for another failure. Only in a terminal; `CROSSVET_STATUS=0` turns it off.
- `crossvet doctor` says whether Herdr's `hc` command is installed, and its version.
- [docs/HERDR.md](docs/HERDR.md): running Claude Code, Codex and other agents in Herdr through Crossvet, so they share one log and one set of spend caps.
- `tests/live/test_herdr_live.py`: two checks against a real `hc` that call no model. They use a short scratch path because macOS allows only 103 bytes for Herdr's socket path.
- Built-in models `anthropic:claude-fable-5-2` (`fable`, $8 / $40), `openai:gpt-6.2-astra` (`astra`, $8 / $40) and `openai:gpt-6.2-sol` ($2 / $10), each called live on 2026-12-02. Short names, slots and the default model are unchanged.
- [docs/live-runs/2026-12-02-v3.6.2.md](docs/live-runs/2026-12-02-v3.6.2.md): the weekly check on 3.6.2 (26 of 26) and the README quick start run from a clean install with two vendors.
- [docs/live-runs/2026-12-03-v3.7.0.md](docs/live-runs/2026-12-03-v3.7.0.md): this release's live run (31 of 31, $0.070) and a first Google answer through `crossvet ask`.

## [3.6.2] - 2026-11-30

The README leads with one chat and any model; routing and evaluation get their own guide. No code changes.

### Changed
- README: opens with a real two-vendor conversation (`crossvet chat`, `/model`, `/cost`), then a quick start and "your first two-model chat" steps, then the apps. Routing, review, scoring and benchmarks moved to the new guide, with one review example left in the README.
- Quick start: the keys file is created with `touch` and filled by hand. It used to copy `.env.example`, which exists in a clone but not after `uv tool install`, so the step failed from a clean install. `docs/SETUP.md` says the same.

### Added
- [docs/ROUTING-AND-EVALUATION.md](docs/ROUTING-AND-EVALUATION.md): `auto` and `/why`, second-vendor review against a diff, the benchmark results, ratings, judging, routing from scores and reports, with the live checks for each.

## [3.6.1] - 2026-11-27

`crossvet sync` works with Langfuse v4 again.

### Fixed
- Langfuse Cloud removed its legacy ingestion for traces on 2026-11-16, so `crossvet sync` failed with HTTP 410. Answers now go to `/api/public/otel/v1/traces` as OTLP/HTTP JSON spans of type `generation` (model, input, output, token usage, cost, session, tags, Crossvet's decision as metadata); scores still go as `score-create` events; ratings added in Langfuse are read from `/api/public/v3/scores`.
- Score ids sent to Langfuse now include a per-install id. Langfuse upserts scores by id, so two Crossvet installs (or a reset log) sharing a project overwrote each other's ratings.
- A refused trace upload stops before any score is sent and leaves the sync cursor where it was.

### Added
- A live check that a synced answer and its rating show up in Langfuse.

## [3.6.0] - 2026-11-27

Repeated benchmark runs, so a steady catch can be told from a lucky one.

### Added
- `crossvet bench --review --repeat N`: each change is reviewed N times; rows carry a `run` number, and the results page adds "bugs caught every run" and "bugs caught in some runs" per reviewer and an N-of-N cell per case.
- Three runs of the hard set: [docs/benchmarks/2026-11-27-review-hard-repeat](docs/benchmarks/2026-11-27-review-hard-repeat/README.md).

### Changed
- GitHub Actions: gitleaks-action 2 → 3 (Dependabot #23).

## [3.5.0] - 2026-11-26

A harder review benchmark that also counts false alarms.

### Added
- `crossvet bench --review --set hard`: twelve subtler planted bugs and six clean changes, each cut from Crossvet's real source (a test checks every context line against the file). A blocker or major finding on a clean change counts as a false alarm; the results page has a false-alarm column. `--set all` runs both sets.
- Benchmark rows record why each dropped finding was dropped (`why_dropped`).
- The hard set's first run: [docs/benchmarks/2026-11-26-review-hard](docs/benchmarks/2026-11-26-review-hard/README.md).
- The README shows a real `crossvet chat` session switching models mid-conversation.

## [3.4.0] - 2026-11-26

The daily driver: run Crossvet in the background on your computer, or on a server.

### Added
- `crossvet service install|status|uninstall`: launchd agents on macOS and systemd user units on Linux for the server (127.0.0.1, started at login, restarted if it stops) and, with `--weekly`, a Monday job that runs `score run`, `tune auto` and `report --week --json` and keeps the report (`service.py`).
- A `Dockerfile` (non-root, health check; refuses to listen beyond localhost without a 16+ character `CROSSVET_TOKEN`) and a `compose.yaml` (port on 127.0.0.1, data in a volume), with a Komodo note, in [docs/DEPLOY.md](docs/DEPLOY.md).
- `.crossvet/` (review records) is ignored in this repository.

## [3.3.0] - 2026-11-26

Route from scores: the cheapest model that your judged answers show is good enough.

### Added
- `[router] use = "scores"`: `auto` puts first, for each kind of task, the cheapest model whose cautious judged score is within `margin` of the best, among models with at least `min_scores` judged answers; `explore` (5%) of these requests try the second choice. Too few scores or an untrusted judge, and the rules decide; the reason says which. Accepted routes still win.
- `crossvet tune scores`: proposals from the leaderboard, with evidence. `crossvet tune auto` (only with `[router] auto_tune = true`): rolls back score routes that did worse than the model they replaced, then accepts at most one proposal per kind a week.
- `crossvet report --week [--json]`: answers, spend, the saving against the strongest model at list price, the mean judged score against the week before, and route changes.
- A weekly n8n workflow and a Windmill script in `integrations/`.
- `[router]` settings `use`, `margin`, `explore`, `min_scores`, `auto_tune`.

## [3.2.0] - 2026-11-26

Scores from your own use: an opt-in judge, shadow answers, calibration and a leaderboard.

### Added
- `crossvet score run`: a judge from another vendor scores a sample of recent answers 1 to 5 against a rubric for the kind of task; its JSON is read in code; its spend has its own daily cap (`score.py`).
- `crossvet score shadow`: a cheaper model answers a sample of judged questions in the background and is judged the same way.
- `crossvet score calibrate`: the judge's agreement and bias against your ratings, overall and per kind; a judge that agrees less than 70% (10+ pairs) is flagged and not used for routing.
- `crossvet leaderboard` and the MCP tool `leaderboard`: mean and cautious score and cost per answer, per model and kind of task.
- `[score]` settings (`enabled` off by default, `sample`, `judge`, `max_usd_per_day`, `apps`, `shadow`, `shadow_sample`, `shadow_model`); judge scores sync to Langfuse as `judge_score`.

### Changed
- "Answer in one sentence" no longer makes a question count as a summary (found by the live run: the judge graded a plain question against the summary rubric).

## [3.1.0] - 2026-11-26

Another vendor reviews your change, and only findings that match the diff are shown.

### Added
- `crossvet review` (`--staged`, `--base`, or a diff on standard input) and the MCP tool `review_diff`: a reviewer from another vendor than the author model answers in JSON; each finding is kept only when its file, new-side line, quote and severity check out against the diff (`review.py`). Dropped findings are counted with the reason.
- `--fix`: the author model writes a patch for the kept findings, kept only if `git apply --check` accepts it; `--apply --rounds N` applies it and reviews again (at most 3 rounds). Every review leaves a decision record (lab file and `.crossvet/reviews/`).
- The review benchmark, `crossvet bench --review`: twelve changes to Crossvet's own code with one planted bug each, catches counted in code (`review_bench.py`), with the run of 2026-11-26 in `docs/benchmarks/`.
- A Claude Code plugin (`/crossvet-review` and the `crossvet-review` skill; `.claude-plugin/marketplace.json`), and skills for Codex and Hermes, in `integrations/`.

## [3.0.0] - 2026-11-26

Pick the model yourself, or let Crossvet choose and show why. Everything 2.x did still works the same; choosing is opt-in per request. Moving from 2.x or 1.x: [docs/MIGRATING.md](docs/MIGRATING.md).

### Added
- `auto`, `crossvet/<slot>` and `crossvet/<goal>` as model names (`routing.py`): the kind of task (from text rules, `classify.py`) picks a slot, the goal orders it, and each choice is explained (`/why`, `crossvet route`, `crossvet why`, the `decision` block in responses) and recorded with every attempt.
- Escalation for `auto`: after an error, an empty answer or invalid JSON (JSON answers are held back until checked), the next model on the ladder is tried, at most `[router] max_steps` times. A named model is never switched.
- Private requests under `auto` (keys, card and ID numbers, "confidential", `[private]`) only go to the `private` slot, and are refused when it is empty.
- Settings `[slots]`, `[routes]`, `[router]` (`goal`, `escalate`, `max_steps`, `private_auto`, `long_chars`) and `[lab]`; built-in slots from the models your keys can call.
- A second local file, `lab.db` (`lab.py`): decisions, ratings, notes, accepted routes and handoffs, keyed by turn id; the log keeps its schema.
- Ratings: `/good`, `/bad`, `crossvet rate`, `rate_answer`. Tuning: `crossvet tune` proposes routes from ratings; nothing changes until you accept, and accepted routes roll back.
- Several vendors: `crossvet compare` and `compare_models`; `crossvet challenge` and `challenge` (another vendor's verdict, read in code); `crossvet replay` (past questions on another model, blind judge).
- The Sarasota used-car benchmark: `crossvet bench` (28 cases scored in code, optional `--run-code` in a separate process), with the run of 2026-11-25 in `docs/benchmarks/`.
- Notes (`note`, `notes`, `save_note`, `search_memory`, `load_context`), handoffs to Claude Code and Codex (`handoff`, `handoff_submit`, `handoff_status`, `handoff_result`), `report`, `dashboard`, `export`, Langfuse `sync` (and ratings read back), `backup`, `restore` (checks SHA-256 sums) and `prune` (never removes a turn).
- `/retry` and `/retry stronger` in chats; the terminal chat gains `/why`, `/good`, `/bad`, `/retry`.
- 11 MCP tools next to the 3 from 2.x.

### Changed
- "ZIP code", "promo code" and the like no longer count as program code when naming the kind of task, and a short fact followed by one short question counts as a quick task (both found by the live run).
- `crossvet chat route` and the other 1.x spellings work again instead of printing "removed"; `routes`, `feedback` and `learn` point to `tune` and `rate`.

### Fixed
- The log can be used from several threads at once: the server's thread pool and `compare`'s parallel calls share one connection, and simultaneous queries could fail ("bad parameter or other API misuse") or return no row, because sqlite3 reuses one prepared statement for the same SQL. Every statement now runs and is read under one lock (`store.LockedDB`); the lab file uses the same. Found by a live run of `compare`.
