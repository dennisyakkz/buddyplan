"""The running version, as the image was built with it (REQ-BE-073).

The publish workflow sets these from git (scripts/build_info.py); a local build has none of them.
"""

import os
from datetime import date


def version_label() -> str:
    """'Buddyplan vX.Y.Z dd-mm-yyyy', with ' bN' after the version for a beta; 'Buddyplan dev' without build info."""
    version = os.environ.get("BUDDYPLAN_BUILD_VERSION", "").strip()
    if not version:
        return "Buddyplan dev"
    parts = [f"Buddyplan v{version}"]
    beta = os.environ.get("BUDDYPLAN_BUILD_BETA", "").strip()
    if beta.isdigit() and int(beta) > 0:
        parts.append(f"b{int(beta)}")
    try:
        parts.append(date.fromisoformat(os.environ.get("BUDDYPLAN_BUILD_DATE", "").strip()).strftime("%d-%m-%Y"))
    except ValueError:
        pass
    return " ".join(parts)
