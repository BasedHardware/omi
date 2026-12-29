"""Flag vectors (rule coercion, the rollout hash, surface resolution) and the valid trend topics.

Run through gen_vectors.py. Expected values are never typed by hand."""

from typing import Any

from lift import ROOT, lift, write


def flag_vectors() -> None:
    import hashlib
    from dataclasses import dataclass, field, replace
    from typing import Any, Mapping

    ns: dict[str, Any] = {
        'hashlib': hashlib,
        'dataclass': dataclass,
        'field': field,
        'replace': replace,
        'Any': Any,
        'Mapping': Mapping,
        'RECEIPT_LONG_POLL_FLAG_KEY': 'receipt_long_poll',
        'record_evaluation': lambda _key, _enabled: None,
    }
    lift('backend/database/omi_flags.py', {'FLAG_PLATFORMS', 'InvalidFlagPlatformsError', 'parse_platforms'}, ns)
    lift(
        'backend/utils/omi_flags.py',
        {
            '_LONG_SCALE',
            'MOBILE_BATCH_UPLOAD_HOLD',
            'LEGACY_RECEIPT_FINISHED_NOTE_FLAG_KEY',
            'FlagRule',
            'Resolved',
            'Snapshot',
            'rollout_hash',
            'evaluate',
            '_evaluate',
            '_build_number',
            'resolve_surface',
        },
        ns,
    )
    source = (ROOT / 'backend/config/reliability_experiments.py').read_text()
    assert "RECEIPT_LONG_POLL_FLAG_KEY = 'receipt_long_poll'" in source

    pairs = [
        ('simple-flag', 'uid-test-1'),
        ('simple-flag', 'uid-test-2'),
        ('receipt_long_poll', 'uid-test-1'),
        ('mobile-batch-upload-hold', 'uid-test-abc'),
        ('k', ''),
        ('', 'u'),
        ('ключ', 'uid-test-ü'),
    ] + [('rollout', f'uid-test-{i}') for i in range(40)]
    write(
        'rollout_hash.json',
        [
            {
                'key': k,
                'uid': u,
                'hex15': hashlib.sha1(f'{k}.{u}'.encode('utf-8'), usedforsecurity=False).hexdigest()[:15],
                'bucket': repr(ns['rollout_hash'](k, u)),
            }
            for k, u in pairs
        ],
    )

    docs = {
        'a-on': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile', 'macos']},
        'b-off': {'active': False, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'c-half': {
            'active': True,
            'rollout_percentage': 50,
            'surfaces': ['mobile'],
            'variant': 'test',
            'payload': '{"n":1}',
        },
        'd-allow': {'active': True, 'rollout_percentage': 0, 'allow_uids': ['uid-test-1'], 'surfaces': ['mobile']},
        'e-deny': {'active': True, 'rollout_percentage': 100, 'deny_uids': ['uid-test-1'], 'surfaces': ['mobile']},
        'f-ios': {'active': True, 'rollout_percentage': 100, 'platforms': ['ios'], 'surfaces': ['mobile']},
        'g-web': {'active': True, 'rollout_percentage': 100, 'surfaces': ['web-app']},
        'h-truthy': {'active': 1, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'i-empty-variant': {
            'active': True,
            'rollout_percentage': 100,
            'variant': '',
            'payload': '',
            'surfaces': ['mobile'],
        },
        'i-own-payload': {
            'active': True,
            'rollout_percentage': 100,
            'platforms': ['ios'],
            'payload': '{"n":1}',
            'uid_payloads': {'uid-test-1': '{"n":2}', 'uid-test-2': ''},
            'surfaces': ['mobile'],
        },
        'i-own-payload-not-admitted': {
            'active': True,
            'rollout_percentage': 0,
            'uid_payloads': {'uid-test-1': '{"n":2}'},
            'surfaces': ['mobile'],
        },
        'j-over': {'active': True, 'rollout_percentage': 250, 'surfaces': ['mobile']},
        'k-negative': {'active': True, 'rollout_percentage': -5, 'surfaces': ['mobile']},
        'l-tiny': {'active': True, 'rollout_percentage': 0.5, 'surfaces': ['mobile']},
        'mobile-batch-upload-hold': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'receipt_long_poll': {'active': True, 'rollout_percentage': 30, 'surfaces': ['mobile', 'macos']},
        'receipt_finished_note': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'z-no-surface': {'active': True, 'rollout_percentage': 100},
    }
    rules = {key: ns['FlagRule'].from_doc(key, doc) for key, doc in docs.items()}
    ns['snapshot'] = lambda: ns['Snapshot'](7, rules)

    class Env:
        value: str | None = None

        @staticmethod
        def getenv(_name: str) -> str | None:
            return Env.value

    ns['os'] = Env
    requests = []
    for uid in ('uid-test-1', 'uid-test-2', 'uid-test-17'):
        for surface in ('mobile', 'macos', 'web-app', 'windows'):
            for platform in (None, 'ios', 'android', 'IOS'):
                for build, minimum in ((None, None), ('120', '100'), ('99', '100'), ('100', '100'), ('abc', '100')):
                    requests.append((uid, surface, platform, build, minimum))
    for build, minimum in (('0100', '100'), ('1', '0'), ('5', ''), ('５', '1'), ('9' * 30, '9' * 29), ('1', '00')):
        requests.append(('uid-test-1', 'mobile', 'ios', build, minimum))
    rows = []
    for uid, surface, platform, build, minimum in requests:
        Env.value = minimum
        version, resolved = ns['resolve_surface'](uid, surface, platform, app_build=build)
        rows.append(
            {
                'uid': uid,
                'surface': surface,
                'platform': platform,
                'build': build,
                'min_build': minimum,
                'buckets': {key: repr(ns['rollout_hash'](key, uid)) for key in docs},
                'version': version,
                'flags': [[key, r.enabled, r.variant, r.payload] for key, r in resolved.items()],
            }
        )
    write('resolve.json', {'docs': docs, 'requests': rows})


def trend_vectors() -> None:
    ns: dict[str, Any] = {}
    lift(
        'backend/models/trend.py',
        {
            'ceo_options',
            'company_options',
            'software_product_options',
            'hardware_product_options',
            'ai_product_options',
            'valid_items',
        },
        ns,
    )
    write('trend_items.json', sorted(ns['valid_items']))
