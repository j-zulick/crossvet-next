"""Every place that states Crossvet's version says the package version."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def test_the_claude_code_plugin_carries_the_package_version():
    plugin = json.loads((ROOT / "integrations/claude-code/.claude-plugin/plugin.json").read_text())
    assert plugin["version"] == VERSION


def test_the_release_notes_and_changelog_have_this_version():
    assert (ROOT / f"docs/releases/v{VERSION}.md").is_file()
    assert f"## [{VERSION}]" in (ROOT / "CHANGELOG.md").read_text()
