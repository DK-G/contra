"""Shared test setup.

F-96: byrepo writes every returned repository to data/byrepo_seen.json. Tests that run the
byrepo handler must not touch the real log, so every test gets its own empty file.
"""

import pytest

from src.pipeline import repo_seen


@pytest.fixture(autouse=True)
def _isolated_byrepo_seen_log(tmp_path, monkeypatch):
    monkeypatch.setattr(repo_seen, "_SEEN_PATH", tmp_path / "byrepo_seen.json")
