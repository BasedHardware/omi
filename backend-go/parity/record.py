"""Record parity outcomes from Python and redact declared token fields before publishing."""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from testing.port_goldens.__main__ import _record, _refuse_credentials
from testing.port_goldens.snapshot import canonical, case_files, corpus_dir, write_manifest

TOKEN_RULE = 'access-token-digest'
TOKEN_ERROR = '/body/access_token: Python response needs a nonempty compact JWT'


def _jwt_segment(segment: str) -> bytes:
    raw = base64.urlsafe_b64decode(segment + '=' * (-len(segment) % 4))
    if not raw or base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=') != segment:
        raise ValueError(TOKEN_ERROR)
    return raw


def _reject_json_constant(_: str) -> None:
    raise ValueError(TOKEN_ERROR)


def access_token_description(token: object) -> dict:
    try:
        if not isinstance(token, str):
            raise ValueError(TOKEN_ERROR)
        header, claims, signature = token.split('.')
        header = json.loads(_jwt_segment(header).decode('utf-8'), parse_constant=_reject_json_constant)
        claims = json.loads(_jwt_segment(claims).decode('utf-8'), parse_constant=_reject_json_constant)
        _jwt_segment(signature)
        if not isinstance(header, dict) or not isinstance(claims, dict):
            raise ValueError(TOKEN_ERROR)
    except ValueError:
        raise ValueError(TOKEN_ERROR) from None
    return {
        'sha256': sha256(token.encode('ascii')).hexdigest(),
        'header_keys': sorted(header),
        'claim_keys': sorted(claims),
    }


def redact_recording(case: dict) -> bool:
    if TOKEN_RULE not in (case.get('normalize') or []):
        return False
    body = case['then']['body']
    if not isinstance(body, dict):
        raise ValueError(TOKEN_ERROR)
    body['access_token'] = access_token_description(body.get('access_token'))
    return True


def record(unit: str, only: str | None, directory: Path, check: bool, jobs: int) -> int:
    with tempfile.TemporaryDirectory(prefix='parity-record-') as private:
        staged = Path(private)
        status = _record(unit, only, directory, staged, reverse=check, jobs=jobs)
        if status:
            return status

        paths = [path for path in case_files(staged) if only in (None, path.stem)]
        for path in paths:
            case = json.loads(path.read_text(encoding='utf-8'))
            try:
                if redact_recording(case):
                    path.write_text(canonical(case), encoding='utf-8')
            except ValueError as err:
                print(f'NOT RECORDED {case["id"]}: {err}', file=sys.stderr)
                return 2

        manifest = staged / 'MANIFEST.json'
        commit = json.loads(manifest.read_text(encoding='utf-8'))['python']['commit']
        write_manifest(staged, unit, commit)
        if not check:
            for path in [*paths, manifest]:
                shutil.copyfile(path, directory / path.name)
            return 0

        names = sorted({p.name for p in case_files(directory)} | {p.name for p in paths} | {manifest.name})
        differing = [
            name
            for name in names
            if not (directory / name).is_file()
            or not (staged / name).is_file()
            or (directory / name).read_bytes() != (staged / name).read_bytes()
        ]
        for name in differing:
            print(f'DIFFERS {unit}/{name}', file=sys.stderr)
        print(f'RERECORD unit={unit} files={len(names)} identical={len(names) - len(differing)} differing={len(differing)}')
        return int(bool(differing))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unit', required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--case')
    selection.add_argument('--check', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    _refuse_credentials()
    return record(args.unit, args.case, corpus_dir(args.unit), args.check, args.jobs)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
