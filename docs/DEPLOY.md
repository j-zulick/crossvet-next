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
- **Install Crossvet before the service.** The service starts the `crossvet` you ran, by its full path. With a one-off `uvx --from ... crossvet service install` that is a copy in uv's cache, and the service stops working when the cache is cleared; use `uv tool install` first.
- **Weekly job on Linux, installed with 1.0.2 or earlier:** it never ran, because systemd refused its file. After upgrading, run `crossvet service install --weekly` again to replace it, with the same `--port` if you set one (without it, the server moves to 8787). To run it once now: `systemctl --user start crossvet-weekly.service`.
- Weekly reports are kept in `~/.local/share/crossvet/weekly/<date>.json`. `tune auto` changes nothing unless `[router] auto_tune = true`, and `score run` judges nothing unless `[score] enabled = true`.
- `--no-load` writes the files without starting anything, so you can read them first.

Then point Hermes (or any OpenAI-style app) at `http://127.0.0.1:8787/v1` and the MCP apps at `crossvet mcp` as in [CHAT.md](CHAT.md). Leave out `crossvet start` once the service runs.

### After an upgrade: which version is running?

Upgrading the tool does not restart a service that is already running, so compare the two:

```bash
crossvet --version          # the version that is installed
crossvet service status     # the version that is answering: "server: answering on 127.0.0.1:8787 (Crossvet 1.0.13)"
```

If the service still answers with the old version, reinstall it so that it starts again, then check once more:

```bash
crossvet service uninstall && crossvet service install     # add --weekly if you use the Monday job
sleep 5                                                    # it needs a few seconds to start
crossvet service status
```

If it says `not answering`, wait a little and run `crossvet service status` again. On Linux, `crossvet service install` alone leaves a running server as it is. Your settings, log and notes are not touched. If you use another port, add `--port` to `install` and to `status`.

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

### After an upgrade: which version is the container running?

```bash
curl -s http://127.0.0.1:8787/health     # {"status":"ok","version":"1.0.13"}; no token needed
docker compose exec crossvet crossvet --version
```

Both ask the running container. If you still see the old version, the container was not replaced. **Coming from 1.0.1 or earlier, follow the next section instead of this step: it backs up first.** Otherwise run `git pull && docker compose build && docker compose up -d`, wait a few seconds until the server has started, and check again.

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

### The volume has turns but no notes

After the upgrade, `crossvet log` shows turns and `crossvet notes` says `no notes`. If you never saved a note, nothing is wrong. If you did, the volume may hold an older log, and your notes are in the backup you made before the upgrade. Look before you restore, in a copy, because opening a backup can change its files, and `restore` then refuses it:

```bash
docker compose exec crossvet cp -r /data/before-1.0.2 /tmp/look
docker compose exec -e CROSSVET_DB=/tmp/look/chat.db -e CROSSVET_LAB_DB=/tmp/look/lab.db crossvet crossvet log -n 50
docker compose exec -e CROSSVET_DB=/tmp/look/chat.db -e CROSSVET_LAB_DB=/tmp/look/lab.db crossvet crossvet notes -n 1000
```

`log` shows at most the latest 50 turns. Then choose:

- **The backup has no notes either.** There is nothing to restore. Notes that were only in a container that has been replaced cannot be recovered.
- **You want the backup's history.** Restore it. This replaces the volume's turns as well as its notes, including any turns since the upgrade; it does not merge them. Without `--force` it refuses, because the log has turns. Stop sending requests, then run the first line once: it keeps a copy of what is there, and running it again would overwrite that copy with the restored history.

  ```bash
  docker compose exec crossvet crossvet backup /data/volume-before-restore && docker compose exec crossvet crossvet restore --force /data/before-1.0.2
  docker compose exec crossvet crossvet log
  docker compose exec crossvet crossvet notes
  ```

  To undo it, run `docker compose exec crossvet crossvet restore --force /data/volume-before-restore`.
- **You want to keep the volume's turns.** Do not restore. Save the notes you need again, one at a time; they get today's date: `docker compose exec crossvet crossvet note "the text of the note"`. Ratings and the backup's own turns stay in the backup.

If `.env` sets `CROSSVET_LAB_DB` to a path outside `/data`, notes are lost each time the container is replaced, on any version. Stop sending requests, then run `docker compose exec crossvet crossvet backup /data/notes-outside`. Then empty that line, run `docker compose up -d` and check `crossvet notes`. If there are still none, run `docker compose exec crossvet crossvet restore --force /data/notes-outside`. If there are some, they are older notes from the volume, and restoring would replace them: look in a copy of `/data/notes-outside` and choose, as above.
