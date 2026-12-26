"""Replay monthly launch policy over actual user and hourly usage documents."""
import asyncio
import os
from datetime import datetime, timezone, timedelta

os.environ.update(SUBSCRIPTION_LAUNCH_DATE='2020-01-01', STT_SERVICE_MODELS='soniox', SONIOX_API_KEY='unused')
from admission import compact, here, project
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from utils.listen_session_bootstrap import load_listen_connect_base
from utils.stt.streaming import get_stt_service_for_language
from utils.transcribe_decisions import normalize_language
from database import users


async def record():
    db = firestore.Client(project=project, credentials=AnonymousCredentials())
    now = datetime.now(timezone.utc)
    rows = []
    cases = []
    base_cases = [
        ('basic', 0, True, 'en'), ('basic', 17999, False, 'en'), ('basic', 18000, True, 'en'),
        ('basic', 18001, False, 'multi'), ('plus', 89999, True, 'en'), ('plus', 90000, False, 'auto'),
        ('unlimited', 999999, False, 'multi'), ('unlimited_v2', 999999, True, 'en'),
        ('architect', 999999, True, 'en'), ('operator', 999999, False, 'auto'),
    ]
    for plan, seconds, single, language in base_cases:
        cases.append((plan, seconds, single, language, {}))
    cases.extend([
        ('basic', 50, True, 'en', {'status': 'inactive'}),
        ('plus', 30000, True, 'en', {'status': 'inactive'}),
        ('unlimited_v2', 18000, True, 'en', {'end': 1}),
        ('plus', 18001, True, 'en', {'end': 0}),
        ('plus', 89999, True, 'en', {'end': 1, 'promo': dict(plan='plus', expires_at=2000000000)}),
        ('plus', 90000, True, 'en', {'promo': dict(plan='unlimited_v2', expires_at=2000000000)}),
        ('basic', 90000, True, 'en', {'promo': dict(plan='unlimited', expires_at=2000000000, status='active')}),
        ('basic', 18000, True, 'en', {'promo': dict(plan='plus', expires_at=1)}),
        ('basic', 18000, True, 'en', {'promo': dict(plan='plus', expires_at=2100000000, granted_at=2000000000)}),
        ('basic', 18000, True, 'en', {'promo': dict(plan='plus', expires_at=2000000000, status='inactive')}),
        ('basic', 18000, True, 'en', {'promo': dict(plan='unknown', expires_at=2000000000)}),
        ('basic', 18000, True, 'en', {'promo': dict(plan='architect', expires_at=2000000000, granted_at=1)}),
    ])
    for seconds, grants, prior in [
        (18000, [(10, 0, 0)], 0), (18009, [(10, 0, 0)], 0), (18010, [(10, 0, 0)], 0),
        (18500, [(5, 0, 18500)], 0), (18505, [(5, 0, 18500)], 0),
        (18506, [(5, 0, 18500), (2, 0, 18505)], 0),
        (18507, [(5, 0, 18500), (2, 0, 18505)], 0),
        (18000, [(0, 0, 0)], 0), (18000, [(150, -10, 0)], 18149),
        (18000, [(150, -10, 0)], 18150), (18000, [(5, -10, 0), (1, 0, 18000)], 18050),
    ]:
        cases.append(('basic', seconds, True, 'en', dict(grants=grants, prior=prior)))
    for omit in ('subscription', 'transcription_preferences', 'both', 'empty_vocabulary'):
        for seconds in (17999, 18000):
            cases.append(('basic', seconds, False, 'en', dict(omit=omit)))
    cases.append(('basic', 0, False, 'en', dict(omit='both', deleting=True)))
    for plan, seconds, single, language, options in cases:
        uid = 'uid-test-launch-' + str(len(rows))
        user = db.document('users/' + uid)
        sub = dict(plan=plan, status=options.get('status', 'active'), current_period_end=options.get('end', 2000000000))
        profile = dict(uid=uid, subscription=sub, transcription_preferences=dict(single_language_mode=single))
        if 'promo' in options:
            profile['subscription_promo'] = options['promo']
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if 'grants' in options:
            profile['support_transcription_credit'] = {
                str(i): dict(seconds=n, granted_at=int(start.timestamp()) + offset,
                             expires_at=int(start.timestamp()) + 40 * 86400,
                             baseline_seconds=baseline, allowance_seconds=18000)
                for i, (n, offset, baseline) in enumerate(options['grants'])}
            prev = start - timedelta(days=1)
            key = prev.strftime('%Y-%m-01-00')
            user.collection('hourly_usage').document(key).set(dict(
                id=key, year=prev.year, month=prev.month, transcription_seconds=options['prior']))
        omit = options.get('omit')
        if omit == 'both':
            profile = dict(uid=uid)
        elif omit == 'empty_vocabulary':
            profile['transcription_preferences'] = dict(vocabulary=[])
        elif omit:
            profile.pop(omit)
        user.set(profile)
        for hour, value in enumerate([seconds // 2, seconds - seconds // 2]):
            key = now.strftime('%Y-%m-01-0') + str(hour)
            user.collection('hourly_usage').document(key).set(dict(
                id=key, year=now.year, month=now.month, transcription_seconds=value))
        if options.get('deleting'):
            db.document('account_deletions/' + uid).set(dict(wipe_status='pending_deletion'))
        base = await load_listen_connect_base(uid, source='phone', use_custom_stt=False)
        assert base.user_exists and base.transcription_prefs['single_language_mode'] == single
        service, selected, model = get_stt_service_for_language(normalize_language(language), multi_lang_enabled=not single)
        assert model == 'soniox' and service.value == 'soniox', (model, service)
        if omit:
            stored = user.get().to_dict()
            if 'subscription' not in profile:
                options['created'] = stored.pop('subscription', None)
            assert stored == profile
            if options.get('deleting'):
                assert options['created'] is None
        valid = users.get_user_valid_subscription(uid)
        rows.append(dict(plan=plan, seconds=seconds, single=single, language=language, selected=selected,
                         warning=bool(valid and valid.plan.value == 'plus' and not base.user_has_credits),
                         options=options,
                         managed=base.user_has_credits))
    here.joinpath('bootstrap.json').write_bytes(compact(rows) + b'\n')


asyncio.run(record())
