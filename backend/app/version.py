"""The running version, as the image was built with it (REQ-BE-073).

A release image gets it as BUDDYPLAN_BUILD_* environment variables (the publish workflow, from
scripts/build_info.py). A build of main (Coolify) gets build_info.json beside the app, written by the
Dockerfile's buildinfo stage (scripts/build_info_github.py). A local run has neither.
"""

import json
import os
from datetime import date
from pathlib import Path

BUILD_INFO_FILE = Path(__file__).resolve().parent.parent / "build_info.json"


def _build_info() -> dict:
    version = os.environ.get("BUDDYPLAN_BUILD_VERSION", "").strip()
    if version:
        return {
            "version": version,
            "beta": os.environ.get("BUDDYPLAN_BUILD_BETA", "").strip(),
            "date": os.environ.get("BUDDYPLAN_BUILD_DATE", "").strip(),
        }
    try:
        info = json.loads(BUILD_INFO_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def release_version() -> str | None:
    """The release X.Y.Z this backend is, also for a beta of it; None without build information (REQ-BE-076)."""
    version = str(_build_info().get("version") or "").strip()
    parts = version.split(".")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return version
    return None


def version_label() -> str:
    """'Buddyplan vX.Y.Z dd-mm-yyyy', with ' bN' after the version for a beta; 'Buddyplan dev' without build info."""
    info = _build_info()
    version = str(info.get("version") or "").strip()
    if not version:
        return "Buddyplan dev"
    parts = [f"Buddyplan v{version}"]
    beta = str(info.get("beta") or "").strip()
    if beta.isdigit() and int(beta) > 0:
        parts.append(f"b{int(beta)}")
    try:
        parts.append(date.fromisoformat(str(info.get("date") or "")).strftime("%d-%m-%Y"))
    except ValueError:
        pass
    return " ".join(parts)
