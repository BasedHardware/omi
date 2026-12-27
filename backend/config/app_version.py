"""App version text (``1.0.610+1234``, ``v0.12.197+12197-macos``) as something that can be compared."""

import re

# The apps that send ``X-App-Platform`` and ``X-App-Version`` with every request.
APP_PLATFORMS = ('ios', 'android', 'macos', 'windows')

_VERSION = re.compile(r'v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:\+(\d{1,9}))?(?:[-+].*)?', re.ASCII)


def parse_app_version(text: object) -> tuple[int, int, int, int] | None:
    """Major, minor, patch and build (0 when absent); None for anything that is not clearly a version."""
    match = _VERSION.fullmatch(text.strip()) if isinstance(text, str) else None
    if match is None:
        return None
    major, minor, patch, build = match.groups()
    return int(major), int(minor), int(patch), int(build or 0)
