"""The release workflow publishes nothing before the tests and the build have passed."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"


def jobs() -> dict[str, str]:
    """Return the text of each job, by name."""
    parts = re.split(r"^  ([\w-]+):\n", WORKFLOW.read_text().split("\njobs:\n", 1)[1], flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def needs(job: str) -> set[str]:
    """Return every job that must succeed before ``job`` starts."""
    line = re.search(r"^    needs: (.+)$", jobs()[job], flags=re.MULTILINE)
    direct = set(re.findall(r"[\w-]+", line[1])) if line else set()
    return direct.union(*(needs(d) for d in direct))


def test_a_fix_for_a_failed_release_starts_the_release_again():
    push = WORKFLOW.read_text().split("  push:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "branches: [main]" in push and "paths" not in push


def test_only_a_job_that_waits_for_the_tests_can_publish():
    assert "pytest tests/unit" in jobs()["build"] and "uv build" in jobs()["build"]
    writers = [name for name, text in jobs().items() if re.search(r"contents: write|gh release (create|upload|edit)|gh-action-pypi", text)]
    assert "github-release" in writers and "publish" in writers
    assert all("build" in needs(name) for name in writers), writers
