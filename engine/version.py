"""Single source of truth for Hachimitex application version and semver comparison."""

from __future__ import annotations

import re
from typing import Tuple

APP_VERSION = "0.9.0"
UPDATE_CHECK_URL = "https://hachimitex.pages.dev/api/latest-release"
UPDATE_DOWNLOAD_BASE = "https://hachimitex.pages.dev/dl"
GITHUB_RELEASE_API = "https://api.github.com/repos/shilinli48-ux/Hachimitex/releases/latest"
HOT_UPDATE_ASSET_NAME = "Hachimitex-HotUpdate.zip"
WEBSITE_URL = "https://hachimitex.pages.dev"


def parse_version(raw: str) -> Tuple[int, int, int]:
    """Parse a version tag like 'v0.3.5' or '0.3.5-beta' into a 3-tuple of ints."""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(raw or "").strip())
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(candidate: str, current: str) -> bool:
    return parse_version(candidate) > parse_version(current)
