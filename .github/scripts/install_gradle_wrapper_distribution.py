#!/usr/bin/env python3
"""Fetch the Gradle wrapper distribution before Gradle runs, with retries.

The Gradle wrapper (`org.gradle.wrapper.Download`) fetches its distribution
exactly once, with no retry, so one transient 5xx from the release CDN ends the
job as a check failure before any app code runs. Mobile PR Checks run
49860479088 attempt 1 (job 153651667084) died that way in "Android JVM Unit
Tests":

    Downloading https://services.gradle.org/distributions/gradle-8.14.2-all.zip
    Exception in thread "main" java.io.IOException: Server returned HTTP
    response code: 504 for URL: https://github.com/gradle/gradle-distributions/
    releases/download/v8.14.2/gradle-8.14.2-all.zip

Attempt 2 of the same commit passed 13 minutes later, so the commit and the
Gradle version were not the defect. services.gradle.org and downloads.gradle.org
both 307-redirect to that GitHub release, so no alternate host avoids the hop;
the fetch itself has to be retried.

This script retries only the fetch. The check it enables is never retried: once
the distribution is in place, the calling job runs Gradle once and a real test
failure fails on its first run with its own output.

It writes the zip where the wrapper looks for it — `<base>/<path>/<dist>/<hash>/
<dist>.zip`, with `<hash>` the base-36 MD5 of the distribution URL that Gradle's
`PathAssembler` uses — so no wrapper or Gradle change is involved, and a hash
that ever drifts from Gradle's own just makes this a no-op (the wrapper then
fetches as it does today). A zip is moved into place only after its CRCs, entry
list and `Content-Length` all agree, and an interrupted transfer is deleted
rather than resumed: the wrapper treats any existing zip as complete, so a
truncated one would fail its extraction instead of downloading again.

Liveness, not elapsed time, bounds an attempt, for the reason
install_android_ndk.py documents: the observed failure is a host that stops
sending (the 504 arrived 121 s after the download started), and a wall-clock
kill would also abort a slow-but-healthy 220 MB transfer.

Called by every Gradle-invoking job in mobile-app-checks.yml; asserted by
.github/scripts/test_mobile_ci_infra_guards.py and covered by
.github/scripts/test_install_gradle_wrapper_distribution.py.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

# Three attempts ride out a CDN incident of a few minutes without outlasting the
# tightest Android Gradle job ceiling: a stalled attempt is cut after the stall
# timeout, so the whole sequence stays under three minutes in the common case.
DEFAULT_ATTEMPTS = 3
# No byte for this long is a wedged transfer, not a slow one. The incident's
# 504 arrived after 121 s of silence, so this aborts sooner than the host does.
DEFAULT_STALL_TIMEOUT_SECONDS = 45.0
# 0 disables the ceiling; the calling job's timeout-minutes is the outer bound.
DEFAULT_ATTEMPT_TIMEOUT_SECONDS = 0.0
DEFAULT_BACKOFF_SECONDS = 10.0
# A transient status is retried; anything else (a 404 for a mistyped version)
# fails on the first attempt, because no retry of it can succeed.
TRANSIENT_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
DOWNLOAD_CHUNK_BYTES = 1 << 16
# Escapes Java .properties files use; Gradle writes `distributionUrl=https\://…`.
_PROPERTY_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "f": "\f"}


class TransientFetchError(Exception):
    """One attempt failed for a reason a later attempt can survive."""


class PermanentFetchError(Exception):
    """One attempt failed for a reason no later attempt can survive."""


@dataclass(frozen=True)
class Distribution:
    """Where the wrapper expects one distribution's zip and install marker."""

    url: str
    name: str
    zip_path: Path
    marker_path: Path

    @property
    def installed(self) -> bool:
        return self.marker_path.is_file()


def _unescape_property(value: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char != "\\" or index + 1 >= len(value):
            out.append(char)
            index += 1
            continue
        following = value[index + 1]
        if following == "u" and index + 5 < len(value):
            try:
                out.append(chr(int(value[index + 2 : index + 6], 16)))
            except ValueError:
                out.append(following)
                index += 2
                continue
            index += 6
            continue
        out.append(_PROPERTY_ESCAPES.get(following, following))
        index += 2
    return "".join(out)


def read_properties(path: Path) -> dict[str, str]:
    """Parse the subset of Java .properties the wrapper reads."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped[0] in "#!":
            continue
        separator = min(
            (
                index
                for index in (stripped.find("="), stripped.find(":"))
                if index >= 0
            ),
            default=-1,
        )
        if separator < 0:
            continue
        key = stripped[:separator].strip()
        values[key] = _unescape_property(stripped[separator + 1 :].strip())
    return values


def base36_md5(text: str) -> str:
    """Gradle's PathAssembler hash: base-36 of the URL's MD5, unsigned.

    `org.gradle.wrapper.PathAssembler.getHash` hashes the distribution URL and
    renders it with `new BigInteger(1, digest).toString(36)`; the leading-zero
    suppression that base-36 conversion implies is part of the contract, so
    this reproduces it exactly rather than using a padded digest.
    """
    digest = hashlib.md5(text.encode()).digest()
    number = int.from_bytes(digest, "big")
    if number == 0:
        return "0"
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    encoded: list[str] = []
    while number:
        number, remainder = divmod(number, 36)
        encoded.append(digits[remainder])
    return "".join(reversed(encoded))


def _base_directory(base: str, gradle_user_home: Path) -> Path:
    """Resolve a wrapper base name; PROJECT has no analogue in CI, so it fails."""
    normalized = (base or "GRADLE_USER_HOME").strip().upper()
    if normalized == "GRADLE_USER_HOME":
        return gradle_user_home
    raise PermanentFetchError(
        f"unsupported Gradle distribution base {base!r}: only GRADLE_USER_HOME is installed by CI"
    )


def resolve_distribution(properties: dict[str, str], gradle_user_home: Path) -> Distribution:
    url = properties.get("distributionUrl", "").strip()
    if not url:
        raise PermanentFetchError("gradle-wrapper.properties declares no distributionUrl")
    name = url.rsplit("/", 1)[-1]
    if not name.endswith(".zip"):
        raise PermanentFetchError(f"distributionUrl is not a zip archive: {url}")
    distribution_name = name[: -len(".zip")]
    hash_directory = f"{distribution_name}/{base36_md5(url)}"
    zip_root = _base_directory(properties.get("zipStoreBase", ""), gradle_user_home)
    zip_path = (
        zip_root / (properties.get("zipStorePath") or "wrapper/dists") / hash_directory / name
    )
    dist_root = _base_directory(properties.get("distributionBase", ""), gradle_user_home)
    marker_path = (
        dist_root
        / (properties.get("distributionPath") or "wrapper/dists")
        / hash_directory
        / f"{name}.ok"
    )
    return Distribution(
        url=url, name=distribution_name, zip_path=zip_path, marker_path=marker_path
    )


def expected_root_directory(distribution: Distribution) -> str:
    """`gradle-8.14.2-all` installs a zip whose single root is `gradle-8.14.2`."""
    return re.sub(r"-(all|bin)$", "", distribution.name)


def verify_archive(part: Path, distribution: Distribution, expected_bytes: int | None) -> None:
    """Reject a truncated or foreign body before it can become the wrapper's zip."""
    if expected_bytes is not None and part.stat().st_size != expected_bytes:
        raise TransientFetchError(
            f"truncated download: {part.stat().st_size} of {expected_bytes} bytes"
        )
    try:
        with zipfile.ZipFile(part) as archive:
            names = archive.namelist()
            if not names:
                raise TransientFetchError("downloaded archive is empty")
            root = expected_root_directory(distribution) + "/"
            if not any(name.startswith(root) for name in names):
                raise TransientFetchError(f"downloaded archive has no {root} root directory")
            # CRCs catch a body truncated mid-stream that Content-Length could
            # not describe (a chunked response).
            corrupt = archive.testzip()
            if corrupt is not None:
                raise TransientFetchError(f"downloaded archive fails its CRC at {corrupt}")
    except zipfile.BadZipFile as error:
        raise TransientFetchError(f"downloaded archive is not a zip: {error}") from error


def fetch_once(
    distribution: Distribution,
    stall_timeout: float,
    attempt_timeout: float,
) -> None:
    """Download one distribution zip into the wrapper's store, verified."""
    destination = distribution.zip_path
    part = destination.with_name(destination.name + ".part")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # The wrapper treats any present zip as complete, so every attempt starts
    # from nothing rather than resuming a body of unknown provenance.
    for stale in (part, destination):
        stale.unlink(missing_ok=True)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(distribution.url, timeout=stall_timeout) as response:
            status = getattr(response, "status", None) or 200
            if status != 200:
                if status in TRANSIENT_HTTP_STATUSES:
                    raise TransientFetchError(f"HTTP {status} for {distribution.url}")
                raise PermanentFetchError(f"HTTP {status} for {distribution.url}")
            header = response.headers.get("Content-Length")
            expected_bytes = int(header) if header and header.isdigit() else None
            written = 0
            with part.open("wb") as handle:
                while True:
                    if attempt_timeout > 0 and time.monotonic() - started > attempt_timeout:
                        raise TransientFetchError(
                            f"transfer exceeded its {attempt_timeout:.0f}s ceiling"
                        )
                    chunk = response.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    handle.write(chunk)
                    written += len(chunk)
            if written == 0:
                raise TransientFetchError("downloaded zero bytes")
        verify_archive(part, distribution, expected_bytes)
        os.replace(part, destination)
    except urllib.error.HTTPError as error:
        part.unlink(missing_ok=True)
        if error.code in TRANSIENT_HTTP_STATUSES:
            raise TransientFetchError(f"HTTP {error.code} for {distribution.url}") from error
        raise PermanentFetchError(f"HTTP {error.code} for {distribution.url}") from error
    except (
        urllib.error.URLError,
        socket.timeout,
        TimeoutError,
        ConnectionError,
        http.client.HTTPException,
    ) as error:
        part.unlink(missing_ok=True)
        raise TransientFetchError(f"{type(error).__name__}: {error}") from error
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def install(
    distribution: Distribution,
    attempts: int,
    stall_timeout: float,
    attempt_timeout: float,
    backoff: float,
) -> int:
    for attempt in range(1, attempts + 1):
        try:
            fetch_once(distribution, stall_timeout, attempt_timeout)
        except PermanentFetchError as error:
            print(
                f"::error title=Gradle distribution fetch::{error}", file=sys.stderr
            )
            return 1
        except TransientFetchError as error:
            print(
                "::warning title=Gradle distribution fetch retry::"
                f"attempt {attempt}/{attempts} failed: {error}",
                file=sys.stderr,
            )
            if attempt == attempts:
                break
            if backoff > 0:
                time.sleep(backoff * (2 ** (attempt - 1)))
            continue
        print(
            f"Gradle distribution {distribution.name} ready at {distribution.zip_path} "
            f"(attempt {attempt}/{attempts})"
        )
        return 0
    print(
        "::error title=Gradle distribution fetch::"
        f"{distribution.url} did not download after {attempts} attempts",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install the Gradle wrapper distribution ahead of Gradle, with retries."
    )
    parser.add_argument(
        "--wrapper-properties",
        default="app/android/gradle/wrapper/gradle-wrapper.properties",
        help="gradle-wrapper.properties to read (default: %(default)s)",
    )
    parser.add_argument(
        "--gradle-user-home",
        default=os.environ.get("GRADLE_USER_HOME") or str(Path.home() / ".gradle"),
        help="GRADLE_USER_HOME to install into (default: $GRADLE_USER_HOME)",
    )
    parser.add_argument(
        "--attempts",
        type=int,
        default=DEFAULT_ATTEMPTS,
        help="total download attempts (default: %(default)s)",
    )
    parser.add_argument(
        "--stall-timeout",
        type=float,
        default=DEFAULT_STALL_TIMEOUT_SECONDS,
        help="abort an attempt after this many seconds without a byte (default: %(default)s)",
    )
    parser.add_argument(
        "--attempt-timeout",
        type=float,
        default=DEFAULT_ATTEMPT_TIMEOUT_SECONDS,
        help="optional hard ceiling per attempt in seconds; 0 leaves the job ceiling as the bound",
    )
    parser.add_argument(
        "--backoff",
        type=float,
        default=DEFAULT_BACKOFF_SECONDS,
        help="first retry delay in seconds, doubled per attempt (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    if args.attempts < 1:
        print("FAIL: --attempts must be at least 1", file=sys.stderr)
        return 2
    properties_path = Path(args.wrapper_properties)
    if not properties_path.is_file():
        print(f"FAIL: no wrapper properties at {properties_path}", file=sys.stderr)
        return 2
    try:
        distribution = resolve_distribution(
            read_properties(properties_path), Path(args.gradle_user_home)
        )
    except PermanentFetchError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2

    if distribution.installed:
        print(
            f"Gradle distribution {distribution.name} already installed at "
            f"{distribution.marker_path.parent}; no download"
        )
        return 0
    return install(
        distribution,
        attempts=args.attempts,
        stall_timeout=args.stall_timeout,
        attempt_timeout=args.attempt_timeout,
        backoff=args.backoff,
    )


if __name__ == "__main__":
    raise SystemExit(main())
