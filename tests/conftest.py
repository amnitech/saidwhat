"""Shared test fixtures."""
import os
import shutil

import pytest

# Starlette's TestClient calls itself "testserver".
os.environ["SAIDWHAT_HOSTS"] = "testserver"

from app.config import PROJECT_DIR, get_config  # noqa: E402


@pytest.fixture(autouse=True)
def project(monkeypatch, tmp_path):
    """Every test works in its own project folder, never in the real one."""
    root = tmp_path / "project"
    root.mkdir()
    shutil.copytree(PROJECT_DIR / "patterns", root / "patterns")
    shutil.copytree(PROJECT_DIR / "profiles", root / "profiles")
    (root / "app").symlink_to(PROJECT_DIR / "app")
    monkeypatch.setattr(get_config(), "project_dir", root)
    return root
