# Contributing to Crossvet

Thanks for your interest. Crossvet is a small project; issues and focused pull requests are welcome.

## Before you start
- For anything larger than a fix, open an issue first so we can agree on the approach.
- Read [AGENTS.md](AGENTS.md): the layout, the commands and the rules every change follows. It applies to people and coding agents alike.

## Set up and test
```bash
uv sync --all-extras
uv run pytest tests/unit -q      # offline: no API keys, no network
uvx ruff@0.17.4 check src tests
CROSSVET_LIVE=1 uv run pytest tests/live -q -rs   # real API calls with your keys (about $0.05)
```

Before every push, run `scripts/check-local.sh`: it runs these checks and records the files that passed, and the pre-push hook it installs refuses any others.

## Rules that keep Crossvet honest
- **A named model is never switched.** Crossvet chooses only when a request names `auto`, a slot or a goal, and every choice is explained (`/why`) and recorded.
- **Guards stay in code:** spend caps, refused accounts, limits.
- **Claims match the code.** README text, release notes and docs change in the same pull request as the behavior they describe.
- **Results come only from real runs,** with the date, model ids and cost ([docs/live-runs/](docs/live-runs/)).
- **Design choices get an entry** in [docs/DESIGN-DECISIONS.md](docs/DESIGN-DECISIONS.md): context, decision, cost.
- **Never commit keys** or `.env` contents.

## Publishing and releasing
Maintainers follow these steps; contributors don't need them for a pull request.
- **Check first.** Before publishing, check the default branch, open pull requests, tags, releases, release assets and workflow triggers. If the result already exists, verify it and report its URL instead of making it again.
- **Docs-only changes** go to the default branch through normal review. A release is cut when it is asked for or when distribution needs one: a push to `main` releases the version in `pyproject.toml` if it has no release yet and `docs/releases/v<version>.md` exists, once the tests and the build pass. Published tags are never moved or reused. If a write times out, read the remote state before retrying.
- **Check the candidate you deliver.** Run the required checks above on that exact commit, then follow the user's path: open the rendered docs or demo, or install and run the published wheel when the change is a release.
- **Public examples** lead with the user, their decision and a working result. Recordings, fixtures and measured results are labeled as such (`crossvet demo` labels its recorded answers), every claim links its evidence, upstream credit stays, and public files and assets are checked for credentials and private material before they ship.

## Reporting security issues
Please follow [SECURITY.md](SECURITY.md) and report privately, not in a public issue.

## License
By contributing, you agree that your contribution is licensed under the [MIT License](LICENSE).
