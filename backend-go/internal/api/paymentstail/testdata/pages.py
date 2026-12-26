"""Record public return pages through the port_goldens FastAPI worker."""

import json
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from parity.port_goldens.__main__ import _record_one
from parity.port_goldens.snapshot import loopback_emulator_host

SEEDS = {
    'empty': {},
    'one': {'users/uid-test-owner': {}},
    'many': {f'users/uid-test-{i}': {} for i in range(3)},
    'deleted': {'users/uid-test-owner': {'fields': {'deleted': {'booleanValue': True}}}},
    'locked': {'users/uid-test-owner': {'fields': {'locked': {'booleanValue': True}}}},
    'malformed': {'users/uid-test-owner': {'fields': {'subscription': {'stringValue': 'bad'}}}},
    'other': {'users/uid-test-other': {}},
}


def main():
    host = loopback_emulator_host()
    pages = {}
    for path in ('payments/success', 'payments/cancel', 'payments/portal-return', 'stripe/return/acct_test'):
        for i, (name, docs) in enumerate(SEEDS.items()):
            query = ('', '?session_id=cs_test', '?session_id=a&session_id=b', '?session_id=', '?x=1',
                     '?session_id=%3Ctag%3E', '?session_id=cs_other')[i]
            url = '/v1/' + path + query
            when = {'method': 'GET', 'path': urlsplit(url).path, 'query': parse_qsl(urlsplit(url).query, keep_blank_values=True)}
            if name == 'malformed':
                when['headers'] = [['Authorization', 'Bearer invalid']]
            case = {'unit': 'paymentstail', 'given': {'firestore': docs}, 'when': when}
            result = _record_one(case, len(pages) * 10 + i, host)
            assert not result['errors'], result['errors']
            then = result['then']
            assert not (then['firestore_after'] or then['effects'] or then.get('redis_changed')), then
            assert not any(then['cost'].values()), then
            key = path + '-' + str(then['status'])
            page = pages.setdefault(key, {'urls': {}, 'status': then['status'], 'headers': then['headers'], 'body': then['body']})
            assert page['body'] == then['body'] and page['headers'] == then['headers']
            page['urls'][name] = url
    Path(__file__).with_suffix('.json').write_text(json.dumps(pages, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
