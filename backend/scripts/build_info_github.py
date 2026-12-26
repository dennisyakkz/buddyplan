"""Compute the version a development build of main shows (REQ-BE-073, REQ-BE-074).

Coolify builds the image from main with backend/ as the build context, which holds no git history.
The Dockerfile's buildinfo stage runs this script, which asks GitHub's API instead:

    python build_info_github.py OWNER/REPO HEAD_JSON [COMMIT] > build_info.json

HEAD_JSON is the API's answer for /commits/main (the Dockerfile ADDs it, so the stage runs again after
every merge); COMMIT, when given (Coolify's SOURCE_COMMIT), is used instead of its sha. It prints
{"version": "X.Y.Z", "beta": N, "date": "YYYY-MM-DD"}, or {} when it can't tell. Standard library only.
"""

import json
import re
import sys
import urllib.request
from datetime import datetime

TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
# The merge of a release PR is that release (REQ-BE-073), also before its tag exists: /release
# publishes the tag only after the merge, and Coolify builds the merge at once.
RELEASE_MERGE = re.compile(r"^Merge pull request #\d+ from \S+?/release/v(\d+)\.(\d+)\.(\d+)\b")


def release_of(message: str):
    """The (X, Y, Z) of a release PR's merge commit message, else None."""
    match = RELEASE_MERGE.match(message or "")
    return tuple(int(p) for p in match.groups()) if match else None


def _get(repo: str):
    def get(path: str):
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}{path}", headers={"Accept": "application/vnd.github+json"}
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    return get


def _local_date(iso: str) -> str:
    moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    try:
        from zoneinfo import ZoneInfo

        moment = moment.astimezone(ZoneInfo("Europe/Amsterdam"))
    except Exception:  # no time zone data: the UTC date
        pass
    return moment.date().isoformat()


def build_info(get, head: dict) -> dict:
    """get(path) answers GitHub API paths of the repository; head is the commit to describe."""
    sha = head["sha"]
    date = _local_date(head["commit"]["committer"]["date"])
    tags = []
    for tag in get("/tags?per_page=100"):
        match = TAG.match(tag["name"])
        if match:
            tags.append((tuple(int(p) for p in match.groups()), tag["commit"]["sha"]))
    for numbers, tag_sha in sorted(tags, reverse=True):
        compare = get(f"/compare/{tag_sha}...{sha}")
        if compare["status"] == "identical":
            return {"version": ".".join(map(str, numbers)), "beta": 0, "date": date}
        if compare["status"] != "ahead":
            continue  # not a tag of this commit's history
        # Merges to main since the tag: the first-parent steps from the commit back to the tag, or back
        # to a newer release's merge when its tag does not exist yet.
        first_parent = {c["sha"]: c["parents"][0]["sha"] for c in compare["commits"] if c["parents"]}
        message = {c["sha"]: c.get("commit", {}).get("message", "") for c in compare["commits"]}
        message[sha] = head.get("commit", {}).get("message", "")
        steps, at = 0, sha
        while at != tag_sha:
            release = release_of(message.get(at, ""))
            if release and release > numbers:
                return {"version": ".".join(map(str, release)), "beta": steps, "date": date}
            if at not in first_parent:
                return {}  # more commits than the API lists
            at, steps = first_parent[at], steps + 1
        return {"version": ".".join(map(str, numbers)), "beta": steps, "date": date}
    return {}


def main(argv: list[str]) -> int:
    repo, head_path = argv[1], argv[2]
    commit = argv[3] if len(argv) > 3 else ""
    get = _get(repo)
    try:
        with open(head_path) as f:
            head = json.load(f)
        if commit and commit != head.get("sha"):
            head = get(f"/commits/{commit}")
        info = build_info(get, head)
    except Exception as exc:  # never fail the build over the version
        print(f"build info: {exc}", file=sys.stderr)
        info = {}
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
