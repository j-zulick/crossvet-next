# Running Crossvet every day

## On your own computer (recommended)

```bash
crossvet service install            # the server starts at login and restarts if it stops
crossvet service install --weekly   # and a Monday job: score run, tune auto, report --week --json
crossvet service status             # are the files there, and does http://127.0.0.1:8787/health answer?
crossvet service uninstall
```

- **macOS:** launchd agents in `~/Library/LaunchAgents` (`com.github.j-zulick.crossvet.plist`, and `.weekly.plist`), logs in `~/Library/Logs/crossvet.log` and `crossvet-weekly.log`.
- **Linux:** systemd user units in `~/.config/systemd/user` (`crossvet.service`, and `crossvet-weekly.service` with a timer).
- The server listens on 127.0.0.1 only. Keys come from `~/.config/crossvet/.env`, settings from `~/.config/crossvet/crossvet.toml`, so the service sees what `crossvet start` sees.
- Weekly reports are kept in `~/.local/share/crossvet/weekly/<date>.json`. `tune auto` changes nothing unless `[router] auto_tune = true`, and `score run` judges nothing unless `[score] enabled = true`.
- `--no-load` writes the files without starting anything, so you can read them first.

Then point Hermes (or any OpenAI-style app) at `http://127.0.0.1:8787/v1` and the MCP apps at `crossvet mcp` as in [CHAT.md](CHAT.md). Leave out `crossvet start` once the service runs.

## On a server (a droplet, a home server, Komodo)

The repository has a `Dockerfile` and a `compose.yaml`:

```bash
cp .env.example .env     # add your keys and CROSSVET_TOKEN (16+ characters: openssl rand -base64 24)
docker compose up -d
curl -s http://127.0.0.1:8787/health
```

- The container runs `crossvet serve --host 0.0.0.0` as a non-root user. Without a `CROSSVET_TOKEN` of at least 16 characters it refuses to start, because it would listen beyond localhost.
- `compose.yaml` publishes the port on the server's 127.0.0.1 only. To reach it from elsewhere, put a TLS reverse proxy (Caddy, nginx, Traefik) in front, and send `Authorization: Bearer <CROSSVET_TOKEN>` from your apps.
- The log and the lab file live in the `crossvet-data` volume (`/data/chat.db`, `/data/lab.db`). `docker compose exec crossvet crossvet backup /data/backup` makes a copy with SHA-256 sums.
- **Komodo:** create a Stack from this repository (or your fork) with `compose.yaml` as the compose file, and put the variables from `.env.example` in the Stack's environment. Komodo builds the image and keeps it running.

CI builds the image on every pull request and checks it with [`tests/container/smoke.sh`](../tests/container/smoke.sh): it refuses to start without a token, runs as a non-root user, answers only with the token, and keeps notes when the container is replaced. No provider is called. To run the script yourself you need Docker with Compose, curl and openssl, and port 8787 free.

### Upgrading a container from 1.0.1 or earlier

Up to 1.0.1, a `.env` copied from `.env.example` (with `CROSSVET_DB=` left empty) kept the log and the lab file inside the container instead of the volume, so replacing the container loses them. Copy them out **before** you replace it:

```bash
git pull && docker compose build                                   # the old container keeps running
# stop sending requests, then back up; the new container starts only if the backup worked
docker compose exec crossvet crossvet backup /data/before-1.0.2 && docker compose up -d
docker compose exec crossvet crossvet log                          # are your turns here?
docker compose exec crossvet crossvet notes                        # and your notes?
```

If both are there, you are done: your history was already in the volume. If both are empty, put the backup back:

```bash
docker compose exec crossvet crossvet restore /data/before-1.0.2
```

- Run the backup line once. Running it again after the upgrade overwrites the backup.
- If the backup fails, stop. Do not replace the container, because it holds the only copy.
- `restore` replaces the log and the lab file; it does not merge them. It refuses when either has anything in it. If you find some turns or notes but not the ones you expect, run `crossvet backup /data/volume-before-restore` in the container first, then decide which set to keep; `restore --force` replaces what is there.
- If you mount a folder of the server at `/data` instead of the named volume, it must be writable by user id 10001.
