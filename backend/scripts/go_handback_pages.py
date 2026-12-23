# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""Private Sync child for a checked single-owner start. See go_handback_pages.md."""

import logging
import os
import re
import stat
import sys
from http.client import HTTPConnection

from scripts.go_handback_continue import production_store, require
from scripts.go_handback_start import frame, run
from utils.rollout.runtime_percent import configure_runtime_percent

LIMIT = 1024 * 1024


def metadata(path):
    conn = HTTPConnection('169.254.169.254', timeout=2)
    try:
        conn.request('GET', '/computeMetadata/v1/' + path, headers={'Metadata-Flavor': 'Google'})
        reply = conn.getresponse()
        require(reply.status == 200 and reply.getheader('Metadata-Flavor') == 'Google')
        return reply.read(256).decode('ascii').strip()
    finally:
        conn.close()


def checked_store(revision):
    require(re.fullmatch('backend-sync-[a-z0-9-]+', revision))
    require(os.getenv('K_SERVICE') == 'backend-sync' and os.getenv('K_REVISION') == revision)
    require(os.getenv('GOOGLE_CLOUD_PROJECT') == 'based-hardware' and os.getenv('FIRESTORE_DATABASE_ID') == 'omi-uc1')
    for name in (
        'GOOGLE_APPLICATION_CREDENTIALS',
        'SERVICE_ACCOUNT_JSON',
        'GCE_METADATA_HOST',
        'GCE_METADATA_IP',
        'GRPC_TRACE',
        'PYTHONINSPECT',
        'PYTHONOPTIMIZE',
    ):
        require(not os.getenv(name))
    require(metadata('project/project-id') == 'based-hardware')
    require(
        metadata('instance/service-accounts/default/email') == 'backend-runtime@based-hardware.iam.gserviceaccount.com'
    )
    store = production_store()
    require(store.client._database == 'omi-uc1')
    return store


def main(argv, pipe):
    try:
        require(__debug__ and not sys.gettrace() and not sys.getprofile())
        require(argv in ((), ('--apply-one',), ('--read-back',), ('--verify-reclaim',), ('--reclaim-one',)))
        fd = pipe.fileno()
        require(stat.S_ISFIFO(os.fstat(fd).st_mode))
        revision, request = frame(fd, LIMIT)
        store = checked_store(revision)

        def confirm():
            print('outcome=verify_seal', flush=True)
            observed, proof = frame(fd, LIMIT)
            require(observed == revision)
            return proof

        reclaim = argv in (('--verify-reclaim',), ('--reclaim-one',))
        require(reclaim == ('reclaim_after' in request[3]))
        if reclaim:
            require(request[3]['reclaim_after'] is not None)
        apply = argv in (('--apply-one',), ('--reclaim-one',))
        if apply:
            configure_runtime_percent()
        outcome = run(
            store,
            request,
            apply=apply,
            terminal_screen=confirm,
            paged=True,
            completed=argv == ('--read-back',),
            reclaim_after=request[3].get('reclaim_after'),
        )
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - never disclose pipe input or SDK errors
        outcome = 'stopped'
    print(f'outcome={outcome}', flush=True)
    return int(outcome == 'stopped')


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    sys.exit(main(tuple(sys.argv[1:]), sys.stdin.buffer))
