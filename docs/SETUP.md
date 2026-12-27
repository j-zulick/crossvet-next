# Setup

## Install

Crossvet installs from GitHub (there is no PyPI package). With [uv](https://docs.astral.sh/uv/):

```bash
uv tool install "git+https://github.com/j-zulick/crossvet-next@v1.1.1"
```

`pip install "git+https://github.com/j-zulick/crossvet-next@v1.1.1"` works in a virtual environment too. Python 3.11 to 3.15. Three dependencies: httpx, the MCP Python SDK (1.x or 2.x) and python-dotenv.

Check `crossvet --version` before running the demo or claim examples. This guide expects 1.1.1. If another version runs (an earlier install of 3.11.0, for example), use `type -a crossvet` to see which executable your shell finds first. Use the intended executable by absolute path or update your shell path.

### Install the release wheel

Each [release](https://github.com/j-zulick/crossvet-next/releases) has the wheel and source archive attached, and the release page shows each file's SHA-256. Download `crossvet-1.1.1-py3-none-any.whl`, check it with `shasum -a 256` against that value, set `CROSSVET_WHEEL` to its absolute path, then run:

```bash
review_env="$(mktemp -d)"
uv venv "$review_env/venv"
uv pip install --python "$review_env/venv/bin/python" "$CROSSVET_WHEEL"
"$review_env/venv/bin/crossvet" --version
"$review_env/venv/bin/crossvet" demo
"$review_env/venv/bin/crossvet" claim --schema
```

Expect 1.1.1, 10 passing demo checks, and a JSON input schema. Installing dependencies can require network access. The demo and claim schema need no keys or network. Run a [sample claim packet](CLAIM-DECISIONS.md#try-it) with the same executable.

## Version numbers

Crossvet 1.0.0 and later are a rebuilt line. 1.0.0 was released after 3.11.0, but its number sorts lower, so anything that picks "the newest version" by number prefers 3.11.0. Install by tag (`@v1.1.1`, as above) and check `crossvet --version`. Crossvet is not on PyPI, so `pip install crossvet` does not find any of these versions. The 3.x line was built in an earlier repository, `j-zulick/crossvet`; this repository starts at 1.0.0 and has everything 3.11.0 had.

## Roll back

To go back to the previous release, 1.1.0, which anyone can install from this repository:

```bash
uv tool install --force "git+https://github.com/j-zulick/crossvet-next@v1.1.0"
crossvet --version
```

Expect 1.1.0. Settings and history files are the same. Before going back further, to 1.0.13, take what is new in 1.1.0 out of `crossvet.toml`, if you used it (`[capabilities]`, `[router] plugin` and `[router.options]`): 1.0.13 refuses settings it does not know. The [1.1.0 release](https://github.com/j-zulick/crossvet-next/releases/tag/v1.1.0) also has its wheel, for the [release-wheel steps](#install-the-release-wheel) above. To return, install `@v1.1.1` the same way. With `auto`, 1.0.5 and earlier check only your latest message for private text.

On Linux, 1.0.2 and earlier write a weekly job that systemd refuses to run. Going back further, to 1.0.1, brings back two ways to lose data: `crossvet restore` can replace notes and ratings without asking when the log has no turns, and the container can keep its history outside the volume. Before going back to a 1.0.1 container, set `CROSSVET_DB=/data/chat.db` in `.env`, so it keeps using the volume.

**Second fallback: 3.11.1.** `uv tool install --force "git+https://github.com/j-zulick/crossvet@v3.11.1"` installs the last 3.x release from the earlier public repository, `j-zulick/crossvet`. 3.11.1 is 3.11.0 plus the per-call cap fix that 1.0.x also has; 3.11.0 lacks that fix. Settings and history files work with 1.0.x and 3.11.x.

## Keys

Put the keys you have in `~/.config/crossvet/.env`, one per line (`ANTHROPIC_API_KEY=...`, `OPENAI_API_KEY=...`; every variable is listed in [`.env.example`](../.env.example), which is in the repository, not in the installed tool), or export them in your shell. One provider is enough. Crossvet reads `./.env` first, then `~/.config/crossvet/.env`; a variable already set in the environment wins. Keeping them in `~/.config/crossvet/.env` means `crossvet mcp` finds them whichever folder an app starts it in. Crossvet never prints a key.

## First run

```bash
crossvet start
```

It checks which keys are set (without calling a model), prints the settings for Hermes, Claude Code, Codex, Cursor and T3 Code, and starts the server. Leave it running while you chat from Hermes or another OpenAI-style app; the MCP apps start `crossvet mcp` themselves. `crossvet doctor` repeats the checks at any time. `crossvet init` writes the settings to a file you can edit ([Settings](CHAT.md#settings)).

## Run it every day

`crossvet service install` starts the server at login (launchd on macOS, systemd on Linux); `--weekly` adds the Monday scoring and report job. On a server, use the `Dockerfile` and `compose.yaml`. Details: [DEPLOY.md](DEPLOY.md).

## Connect your apps

See [Using Crossvet](CHAT.md): Hermes and other OpenAI-style apps, then Claude Code, Codex, Cursor and T3 Code.

## From a clone

```bash
git clone https://github.com/j-zulick/crossvet-next && cd crossvet-next
uv sync --all-extras
uv run pytest tests/unit -q                       # offline: no keys, no network
CROSSVET_LIVE=1 uv run pytest tests/live -q -rs   # real API calls with your keys (about $0.05)
```

## If something doesn't work

- `crossvet doctor` names each key that is set or missing, any listed model no key can reach, any model without a price, and the file your chat history is kept in.
- `crossvet demo` replays a recorded two-vendor chat with no keys and no network, and checks the handoff, the prices and the spend cap. If it passes and your own chat fails, the difference is your keys or settings.
- "unknown model": write `provider:model`, or a short name from `crossvet models`.
- A provider that rejected your key or reported a billing or quota problem is not called again until you restart Crossvet.
- The server listens on this computer only. Another address needs `CROSSVET_TOKEN` (at least 16 characters), sent as `Authorization: Bearer <token>`.
- `auto` refuses a request that looks private when no `private` slot is set: add a local model to `[slots] private`, remove the private details, or name a model. It checks the whole conversation, so if an earlier message is the reason, start a new conversation.
- Coming from 2.x or 1.x: [MIGRATING.md](MIGRATING.md).
