#!/usr/bin/env python3
"""Print the version information a backend image is built with (REQ-BE-073, REQ-BE-074).

Usage:
    scripts/build_info.py [REPO]

Prints KEY=VALUE lines, ready for $GITHUB_OUTPUT:
    version=X.Y.Z    the latest vX.Y.Z tag reachable from HEAD
    beta=N           merges to main since that tag (first-parent commits); 0 on the tagged commit
    date=YYYY-MM-DD  the date of HEAD's commit
    image_tag=...    X.Y.Z for a release, X.Y.Z-bN for a beta
"""

import re
import subprocess
import sys


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


# The merge of a release PR is that release (REQ-BE-073), also before its tag exists.
RELEASE_MERGE = re.compile(r"^Merge pull request #\d+ from \S+?/release/v(\d+)\.(\d+)\.(\d+)\b")


def build_info(repo: str = ".") -> dict[str, str]:
    tag = git(repo, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*", "HEAD")
    version = tag.removeprefix("v")
    numbers = tuple(int(p) for p in version.split("."))
    beta = 0
    for line in git(repo, "log", "--first-parent", "--format=%s", f"{tag}..HEAD").splitlines():
        match = RELEASE_MERGE.match(line)
        if match and tuple(int(p) for p in match.groups()) > numbers:
            version = ".".join(match.groups())
            break
        beta += 1
    return {
        "version": version,
        "beta": str(beta),
        "date": git(repo, "show", "-s", "--format=%cs", "HEAD"),
        "image_tag": f"{version}-b{beta}" if beta else version,
    }


if __name__ == "__main__":
    for key, value in build_info(sys.argv[1] if len(sys.argv) > 1 else ".").items():
        print(f"{key}={value}")
