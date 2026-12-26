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
    nav_end = page.text.index("</nav>", page.text.index('<nav class="admin-nav"'))  # directly below the panel
    marker = '<div class="admin-version">'
    start = page.text.index(marker, nav_end) + len(marker)
    assert page.text[nav_end + len("</nav>") : start - len(marker)].strip() == ""
    return page.text[start : page.text.index("</div>", start)]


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

    # The merge of the release PR is the release, also before its tag exists.
    subprocess.run(["git", "switch", "-q", "-c", "release/v0.9.1"], cwd=repo, check=True)
    _commit(repo, "Release v0.9.1.", "2026-12-23T09:00:00", "commit", "--allow-empty")
    subprocess.run(["git", "switch", "-q", "main"], cwd=repo, check=True)
    _commit(
        repo,
        "Merge pull request #9 from owner/release/v0.9.1",
        "2026-12-23T12:00:00",
        "merge",
        "--no-ff",
        "-q",
        "release/v0.9.1",
    )
    assert module.build_info(str(repo))["image_tag"] == "0.9.1"
    subprocess.run(["git", "switch", "-q", "-c", "feature3"], cwd=repo, check=True)
    _commit(repo, "Three.", "2026-12-24T09:00:00", "commit", "--allow-empty")
    subprocess.run(["git", "switch", "-q", "main"], cwd=repo, check=True)
    _commit(repo, "Merge.", "2026-12-24T12:00:00", "merge", "--no-ff", "-q", "feature3")
    assert module.build_info(str(repo))["image_tag"] == "0.9.1-b1"  # the tag still missing
    subprocess.run(["git", "tag", "v0.9.1", "HEAD~1"], cwd=repo, check=True)
    assert module.build_info(str(repo))["image_tag"] == "0.9.1-b1"  # the same with it


def _github_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "build_info_github.py"
    spec = importlib.util.spec_from_file_location("build_info_github", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _commit_json(sha: str, parents: list[str], when: str = "2026-12-21T23:30:00Z", message: str = "") -> dict:
    return {
        "sha": sha,
        "parents": [{"sha": p} for p in parents],
        "commit": {"committer": {"date": when}, "message": message},
    }


def test_build_info_from_github():
    """A build of main without git history (Coolify) gets the version from GitHub's API."""
    module = _github_script()
    # main: tag T (v0.9.0) <- M1 (merge of F1) <- M2 (merge of F2); the feature commits are second parents.
    commits = {
        "M2": _commit_json("M2", ["M1", "F2"]),
        "F2": _commit_json("F2", ["M1"]),
        "M1": _commit_json("M1", ["T", "F1"]),
        "F1": _commit_json("F1", ["T"]),
    }
    tags = [
        {"name": "v0.9.0", "commit": {"sha": "T"}},
        {"name": "v0.8.0", "commit": {"sha": "OLD"}},
        {"name": "v1.0.0", "commit": {"sha": "OTHER"}},  # not in main's history
        {"name": "nightly", "commit": {"sha": "M2"}},
    ]
    behind = {"OTHER"}

    def get(path: str):
        if path.startswith("/tags"):
            return tags
        base, head = path.removeprefix("/compare/").split("...")
        if base in behind:
            return {"status": "diverged", "commits": []}
        if base == head:
            return {"status": "identical", "commits": []}
        order = ["F1", "M1", "F2", "M2"]
        return {"status": "ahead", "commits": [commits[c] for c in order[: order.index(head) + 1]]}

    # 23:30 UTC on 21 December is 22 December in the Netherlands.
    assert module.build_info(get, commits["M2"]) == {"version": "0.9.0", "beta": 2, "date": "2026-12-22"}
    assert module.build_info(get, commits["M1"])["beta"] == 1
    assert module.build_info(get, _commit_json("T", ["OLD"])) == {"version": "0.9.0", "beta": 0, "date": "2026-12-22"}


def test_release_merge_before_its_tag():
    """REQ-BE-073: the build of a release PR's merge shows that release, also when /release publishes
    the tag only after Coolify built the merge; the next merge is its b1."""
    module = _github_script()
    rel = "Merge pull request #64 from owner/release/v0.10.0\n\nRelease v0.10.0."
    commits = {
        "M2": _commit_json("M2", ["R", "F2"], message="Merge pull request #65 from owner/feat/x"),
        "F2": _commit_json("F2", ["R"]),
        "R": _commit_json("R", ["M1", "RB"], message=rel),
        "RB": _commit_json("RB", ["M1"], message="Release v0.10.0."),
        "M1": _commit_json("M1", ["T", "F1"], message="Merge pull request #63 from owner/feat/y"),
        "F1": _commit_json("F1", ["T"]),
    }
    order = ["F1", "M1", "RB", "R", "F2", "M2"]
    tags = [{"name": "v0.9.0", "commit": {"sha": "T"}}]

    def get(path: str):
        if path.startswith("/tags"):
            return tags
        base, head = path.removeprefix("/compare/").split("...")
        if base == head:
            return {"status": "identical", "commits": []}
        start = order.index(base) + 1 if base in order else 0
        return {"status": "ahead", "commits": [commits[c] for c in order[start : order.index(head) + 1]]}

    assert module.build_info(get, commits["R"])["version"] == "0.10.0"
    assert module.build_info(get, commits["R"])["beta"] == 0
    assert module.build_info(get, commits["M2"])["beta"] == 1
    assert module.build_info(get, commits["M1"]) == {"version": "0.9.0", "beta": 1, "date": "2026-12-22"}
    tags.insert(0, {"name": "v0.10.0", "commit": {"sha": "R"}})  # once the tag exists: the same
    assert module.build_info(get, commits["R"])["beta"] == 0
    assert module.build_info(get, commits["M2"])["version"] == "0.10.0"
    assert module.build_info(get, commits["M2"])["beta"] == 1


def test_footer_from_the_build_info_file(browser, monkeypatch, tmp_path):
    """REQ-BE-073: a build of main shows the version from build_info.json."""
    from app import version

    for name in ("BUDDYPLAN_BUILD_VERSION", "BUDDYPLAN_BUILD_BETA", "BUDDYPLAN_BUILD_DATE"):
        monkeypatch.delenv(name, raising=False)
    info = tmp_path / "build_info.json"
    monkeypatch.setattr(version, "BUILD_INFO_FILE", info)
    info.write_text('{"version": "0.9.0", "beta": 3, "date": "2026-12-22"}')
    assert footer(browser) == "Buddyplan v0.9.0 b3 22-12-2026"
    info.write_text("{}")  # GitHub could not be asked
    assert footer(browser) == "Buddyplan dev"


def test_app_version(client, admin_headers, monkeypatch):
    """REQ-BE-076: the release for the apps, without the beta number; null for 'Buddyplan dev'."""
    for name in ("BUDDYPLAN_BUILD_VERSION", "BUDDYPLAN_BUILD_BETA", "BUDDYPLAN_BUILD_DATE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("app.version.BUILD_INFO_FILE", Path("/nonexistent/build_info.json"))
    assert client.get("/api/app/version", headers=admin_headers).json() == {"version": None}
    monkeypatch.setenv("BUDDYPLAN_BUILD_VERSION", "0.12.0")
    monkeypatch.setenv("BUDDYPLAN_BUILD_BETA", "3")
    assert client.get("/api/app/version", headers=admin_headers).json() == {"version": "0.12.0"}
    assert client.get("/api/app/version").status_code == 401
