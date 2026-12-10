# Crossvet with Herdr

[Herdr](https://herdr.dev) runs coding agents in terminals that keep running after you close the window, on this computer or on a server, and shows which one is working, done or waiting for you. Crossvet decides which model an agent talks to, what it costs and keeps the record. Used together, every agent you run in Herdr shares one log and one set of spend caps.

Nothing here is required: Crossvet works the same without Herdr.

## Agents in Herdr that use Crossvet

Connect each agent to Crossvet once, as in the [README](../README.md#use-it-from-the-chat-you-already-have), then start the agent in a Herdr terminal as usual.

| Agent | Connect once |
|---|---|
| Claude Code | `claude mcp add --scope user crossvet -- crossvet mcp` |
| Codex | `codex mcp add crossvet -- crossvet mcp` |
| Hermes, or an agent that takes an OpenAI-style URL | `crossvet start` (keep it running), then `http://127.0.0.1:8787/v1` as a custom provider |

`crossvet log` and `crossvet cost` then show every agent's calls, whichever terminal or machine's Herdr started it, as long as they reach the same Crossvet.

## Crossvet's own status

Run `crossvet chat` in a Herdr terminal and it reports `working`, `idle`, `blocked` or `error` to Herdr ([how](CHAT.md#notes-handoffs-reports-and-backups)). A spend cap or a refused key shows as blocked: the chat needs you. `CROSSVET_STATUS=0` turns the reports off.

`crossvet doctor` says whether Herdr's `hc` command is on this computer.

## Handoffs that survive a restart

By default `crossvet handoff` runs the agent inside Crossvet. In your settings file:

```toml
[handoff]
runner = "herdr"
timeout_seconds = 3600
```

Each handoff then runs in its own Herdr terminal named `crossvet-ID`. It keeps running if Crossvet restarts; `crossvet handoff status ID` shows `working` or `blocked` when the agent reports it, and the terminal to open (`hc attach`, or the Herdr app); `crossvet handoff result ID` brings back what it wrote; `crossvet handoff stop ID` ends it. The agent is started exactly as before: Claude Code in print mode or Codex in its read-only sandbox, no shell, the task as one argument.

## What to know

- Herdr is not a sandbox: an agent in a Herdr terminal has your account's access. Crossvet's caps limit what model calls cost, not what an agent may do to your files.
- An agent running inside tmux inside Herdr cannot report status; run it directly in a Herdr terminal.
- The time limit of a Herdr handoff is checked when you ask for its status.
- Tested live: a real Codex handoff in a Herdr terminal on 2026-12-04 finished with exit code 0 and the right answer ([run](live-runs/2026-12-04-herdr-handoff.md)), and so did a real Claude Code handoff on 2026-12-09 ([run](live-runs/2026-12-09-herdr-claude-code-handoff.md)); `tests/live/test_herdr_live.py` checks the status reports and handoffs without calling a model. Not tested live yet: a blocked handoff taken over in Herdr.
