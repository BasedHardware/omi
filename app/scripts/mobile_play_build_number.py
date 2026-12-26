#!/usr/bin/env python3
"""Check a prod Android tag's build number against the live Google Play floor.

Google Play version codes are global and immutable: once a code is used by
any upload it can never be reused.  The internal-auto lane keeps allocating
``floor + 1`` on every build, so a release tag pinned before those builds can
carry a build number Play has already burned.  The tag is the release
identity and build provenance requires ``build == tag build``, so a spent tag
is refused (naming the next valid code) instead of silently renumbered; the
operator cuts a fresh ``-android-cm`` tag.

The floor covers every Play track and, when given, every uploaded bundle:
a rejected release leaves its bundle on no track, yet its code is burned.

Shorebird Android releases (``OMI_SHOREBIRD_ANDROID=true``) additionally need
odd codes, because iOS owns the even ones in the shared Shorebird app.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from mobile_release_identity import MAX_BUILD_NUMBER
from mobile_store_version import StoreLookupError, parse_play_bundles_output, parse_play_output


class SpentBuildNumberError(ValueError):
    """The tag's build number cannot be published; a new tag is required."""


def minimum_valid_build(floor: int | None, *, shorebird: bool = False) -> int:
    number = 1 if floor is None else floor + 1
    if shorebird and number % 2 == 0:
        number += 1
    return number


def validate_build_number(
    tag_number: int,
    play_output: str,
    play_bundles_output: str | None = None,
    *,
    shorebird: bool = False,
) -> int:
    """Return the tag number if Play can still accept it; otherwise raise.

    ``play_output`` is the raw ``google-play get-latest-build-number`` stdout
    (blank is empty history); ``play_bundles_output`` is the raw
    ``google-play bundles list --json`` stdout.
    """
    snapshots = [parse_play_output(play_output)]
    if play_bundles_output is not None:
        snapshots.append(parse_play_bundles_output(play_bundles_output))
    builds = [s.build_number for s in snapshots if s.status == "available" and s.build_number is not None]
    floor = max(builds) if builds else None
    spent = floor is not None and tag_number <= floor
    wrong_parity = shorebird and tag_number % 2 == 0
    if not spent and not wrong_parity:
        return tag_number
    minimum = minimum_valid_build(floor if spent else tag_number, shorebird=shorebird)
    if minimum > MAX_BUILD_NUMBER:
        raise StoreLookupError("play floor leaves no allocatable build number")
    if spent:
        reason = f"Google Play already used build {floor}"
    else:
        reason = "Shorebird Android releases need an odd build number (iOS owns the even ones)"
    raise SpentBuildNumberError(
        f"tag build {tag_number} cannot be published: {reason}. "
        f"Cut a fresh v<version>+{minimum}-android-cm tag; {minimum} is the minimum next valid build."
    )


def _require_tag_number(value: str) -> int:
    if not value.isdigit() or not value.isascii():
        raise ValueError("tag number must be a positive integer")
    number = int(value)
    if number <= 0:
        raise ValueError("tag number must be a positive integer")
    if number > MAX_BUILD_NUMBER:
        raise ValueError(f"tag number must be <= {MAX_BUILD_NUMBER}")
    return number


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    return Path(path).read_text(encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag-number", required=True)
    parser.add_argument(
        "--play-output",
        required=True,
        help="file containing raw google-play get-latest-build-number stdout, or - for stdin",
    )
    parser.add_argument(
        "--play-bundles-output",
        help="file containing raw google-play bundles list --json stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        tag_number = _require_tag_number(args.tag_number)
        build_number = validate_build_number(
            tag_number,
            _read(args.play_output),
            _read(args.play_bundles_output) if args.play_bundles_output else None,
            shorebird=os.environ.get("OMI_SHOREBIRD_ANDROID") == "true",
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"build_number": build_number, "source": "tag"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
