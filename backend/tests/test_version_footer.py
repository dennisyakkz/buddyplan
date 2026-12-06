"""REQ-BE-073: the running version in the admin footer; the version computed from git (REQ-BE-074)."""

import importlib.util
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME

BUILD_INFO = Path(__file__).resolve().parents[2] / "scripts" / "build_info.py"


@pytest.fixture
def browser() -> TestClient:
    browser = TestClient(app, follow_redirects=False)
    browser.post("/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
    return browser


def footer(browser: TestClient, path: str = "/admin/upgrades") -> str:
    page = browser.get(path)
    assert page.status_code == 200, path
    start = page.text.index('<footer class="admin-version">') + len('<footer class="admin-version">')
    return page.text[start : page.text.index("</footer>", start)]


def test_footer_shows_the_version(browser, monkeypatch):
    for name in ("BUDDYPLAN_BUILD_VERSION", "BUDDYPLAN_BUILD_BETA", "BUDDYPLAN_BUILD_DATE"):
        monkeypatch.delenv(name, raising=False)
    assert footer(browser) == "Buddyplan dev"

    monkeypatch.setenv("BUDDYPLAN_BUILD_VERSION", "0.9.0")
    monkeypatch.setenv("BUDDYPLAN_BUILD_BETA", "0")
    monkeypatch.setenv("BUDDYPLAN_BUILD_DATE", "2026-12-20")
    for path in ("/admin", "/admin/afvalwijzer", "/admin/ai", "/admin/upgrades"):
        assert footer(browser, path) == "Buddyplan v0.9.0 20-12-2026"

    monkeypatch.setenv("BUDDYPLAN_BUILD_BETA", "2")
    monkeypatch.setenv("BUDDYPLAN_BUILD_DATE", "2026-12-21")
    assert footer(browser) == "Buddyplan v0.9.0 b2 21-12-2026"

    assert "admin-version" not in browser.get("/dashboard").text  # only on admin pages


def _commit(repo: Path, message: str, when: str, *args: str) -> None:
    env = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when, "PATH": "/usr/bin:/bin:/usr/local/bin"}
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.test", *args, "-m", message],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
    )


def test_build_info_from_git(tmp_path):
    spec = importlib.util.spec_from_file_location("build_info", BUILD_INFO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    _commit(repo, "Start.", "2026-12-20T10:00:00", "commit", "--allow-empty")
    subprocess.run(["git", "tag", "v0.9.0"], cwd=repo, check=True)
    assert module.build_info(str(repo)) == {
        "version": "0.9.0",
        "beta": "0",
        "date": "2026-12-20",
        "image_tag": "0.9.0",
    }

    for n, day in ((1, "21"), (2, "22")):
        # A feature branch with two commits, merged into main: one beta step.
        subprocess.run(["git", "switch", "-q", "-c", f"feature{n}"], cwd=repo, check=True)
        _commit(repo, "One.", f"2026-12-{day}T09:00:00", "commit", "--allow-empty")
        _commit(repo, "Two.", f"2026-12-{day}T09:30:00", "commit", "--allow-empty")
        subprocess.run(["git", "switch", "-q", "main"], cwd=repo, check=True)
        _commit(repo, "Merge.", f"2026-12-{day}T12:00:00", "merge", "--no-ff", "-q", f"feature{n}")
        info = module.build_info(str(repo))
        assert (info["beta"], info["date"], info["image_tag"]) == (str(n), f"2026-12-{day}", f"0.9.0-b{n}")

    subprocess.run(["git", "tag", "v0.9.1"], cwd=repo, check=True)
    assert module.build_info(str(repo))["image_tag"] == "0.9.1"  # a release starts again
