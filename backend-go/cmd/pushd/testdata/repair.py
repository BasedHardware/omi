"""Rebuild the Go test's sealed recordings from its exact encrypted objects."""
import base64
import json
from pathlib import Path
import sys

import google_crc32c

from objects import objects, repair
from parity.port_goldens.app import _Blocked, _hermetic_app, ProviderStub
from parity.port_goldens.snapshot import loopback_emulator_host


def main():
    loopback_emulator_host()
    project = sys.argv[1]
    assert project.startswith('demo-')
    expected = json.loads(Path(__file__).with_name('repair.json').read_bytes())
    stub, blocked = ProviderStub([]), _Blocked()
    try:
        _hermetic_app(project, stub, blocked, 'pushd', {'ENCRYPTION_SECRET': '0123456789abcdef0123456789abcdef'})
        from database._client import db
        from database import record_projection_rebuild as jobs

        owner = db.collection('users').document('u')
        with objects() as (bucket, saved):
            for item in json.load(sys.stdin):
                meta = item['object']
                data = base64.b64decode(item['data'])
                assert len(data) == int(meta['size'])
                meta.update(crc32c=base64.b64encode(google_crc32c.Checksum(data).digest()).decode())
                saved[meta['name']] = (json.dumps(meta).encode(), data)
            for cid, want in expected.items():
                assert jobs.pending('u', cid)
                actual = repair(owner, cid, bucket)
                assert actual == want, (actual, want)
        assert not blocked.attempts, blocked.attempts
    finally:
        stub.close()


if __name__ == '__main__':
    main()
