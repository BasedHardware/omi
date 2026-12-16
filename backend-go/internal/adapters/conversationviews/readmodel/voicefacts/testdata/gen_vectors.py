"""Write vectors.json: Python's own answers for voicefacts (SCA-9191). Synthetic data only.

Run from backend/ on origin/main with a synthetic secret (never a real one):

    ENCRYPTION_SECRET=omi-synthetic-test-secret-0123456789abcdef PYTHONPATH=. \
        .venv/bin/python ../backend-go/internal/adapters/conversationviews/readmodel/voicefacts/testdata/gen_vectors.py

Three sections:
- cases: each runs database/recurring_voices.py:suggestable_ids(uid, read_budget=...) against a
  fake Firestore client and a real ListReadBudget, with datetime.now frozen. It records the
  allowed set, whether Python raised (budget exhaustion or another error) and docs_scanned.
- weights: 2 ** x for the decay exponents, as this Python computes it and correctly rounded
  (60-digit Decimal). Python's own pow is not correctly rounded on every platform.
- random: profiles drawn from SplitMix64 (the Go test draws the same ones), with numpy's owner
  cosine (as owner_safe computes it) and a sequential pure-Python cosine on correctly rounded
  weights, which Go must equal to the bit: a fused multiply-add in Go would break that.
"""

import base64
import hashlib
import json
import math
import os
import platform
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, getcontext

import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from database import recurring_voices as rv
from utils import encryption
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted
from utils.speakers import auto_enroll as pools

getcontext().prec = 60
LN2 = Decimal(2).ln()
UID = 'synthetic-uid-voicefacts'
NOW_US = 1_765_000_000_123_456
NOW = NOW_US / 1e6
DAY = 86400
MASK = (1 << 64) - 1
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vectors.json')


# ---- Fake Firestore: just what budgeted_document_get and read_profiles touch. ----


class Snap:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return None if self._data is None else dict(self._data)


class Ref:
    def __init__(self, store, path):
        self._store, self._path = store, path
        self.id = path.rsplit('/', 1)[-1]

    def get(self, **_):
        return Snap(self._store.get(self._path))

    def collection(self, name):
        return Coll(self._store, self._path + '/' + name)


class Coll:
    def __init__(self, store, path):
        self._store, self._path = store, path

    def document(self, doc_id):
        return Ref(self._store, self._path + '/' + doc_id)


class Client:
    def __init__(self, store):
        self._store = store

    def collection(self, name):
        return Coll(self._store, name)


class Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=FROZEN_US)


FROZEN_US = NOW_US
rv.datetime = Frozen


# ---- Values: one typed encoding drives Python's fake documents and Go's fake getter. ----


class Repeat(str):
    """A long string the vectors file stores as (unit, count)."""

    def __new__(cls, unit, count):
        obj = super().__new__(cls, unit * count)
        obj.unit, obj.count = unit, count
        return obj


def enc(v):
    if isinstance(v, Repeat):
        return {'r': [v.unit, v.count]}
    if isinstance(v, bool):
        return {'b': v}
    if isinstance(v, int):
        return {'i': str(v)}
    if isinstance(v, float):
        return {'d': repr(v)}  # repr round-trips; Go's ParseFloat reads nan and inf too
    if isinstance(v, str):
        return {'s': v}
    if isinstance(v, bytes):
        return {'y': base64.b64encode(v).decode()}
    if v is None:
        return {'n': True}
    if isinstance(v, list) and v and all(type(x) is int for x in v):
        return {'ai': v}  # a list of Firestore integers, compactly
    if isinstance(v, list) and v and all(type(x) is float and math.isfinite(x) for x in v):
        return {'ad': v}  # a list of finite Firestore doubles, compactly
    if isinstance(v, list):
        return {'a': [enc(x) for x in v]}
    if isinstance(v, dict):
        return {'m': {k: enc(x) for k, x in v.items()}}
    raise TypeError(type(v))


def seal_raw(vid, payload, uid=UID):
    nonce = hashlib.sha256(('nonce:' + vid + ':' + payload[:64]).encode()).digest()[:12]
    blob = AESGCM(encryption.derive_key(uid)).encrypt(nonce, payload.encode(), rv._aad(uid, vid))
    return base64.b64encode(nonce + blob).decode()


def seal(vid, profile, *, v=1, model=pools.MODEL, allow_nan=False, aad_vid=None):
    payload = json.dumps({'v': v, 'model': model, **profile}, allow_nan=allow_nan, separators=(',', ':'))
    return seal_raw(aad_vid or vid, payload)


def token(blob):
    return hashlib.sha256(blob.encode()).hexdigest()


def ivec(seed, dim=pools.DIM):
    """A short integer vector: unit() accepts ints, and they keep the sealed blobs small."""
    return [((i * (2 * seed + 3) + seed) % 19) - 9 for i in range(dim)]


OWNER = [1 if i % 2 == 0 else -1 for i in range(pools.DIM)]


def entry(seed, conv, age_s=DAY, vector=None):
    return {'vector': ivec(seed) if vector is None else vector, 'conversation_id': conv, 'at': NOW - age_s}


def recurring(seed, **kw):
    return {'state': kw.pop('state', 'recurring'), 'entries': [entry(seed, 'c1'), entry(seed + 1, 'c2')], **kw}


# ---- Cases. ----

CASES = []


def case(name, owner, profiles=None, *, index=None, extra_docs=None, max_docs=25000, remaining_s=20.0, now_us=NOW_US):
    """profiles: vid -> sealed blob (indexed with its own token) or ('raw-doc', dict, token)."""
    global FROZEN_US
    docs, idx = {}, {}
    for vid, spec in (profiles or {}).items():
        if isinstance(spec, tuple):
            _, doc, tok = spec
            if doc is not None:
                docs[f'users/{UID}/speaker_recurring_voices/{vid}'] = doc
            idx[vid] = tok
        else:
            docs[f'users/{UID}/speaker_recurring_voices/{vid}'] = {'sealed': spec, 'expires_at': 'unused'}
            idx[vid] = token(spec)
    if owner is not None:
        owner = dict(owner)
        if index is not None:
            owner[rv.INDEX] = index
        elif idx:
            owner[rv.INDEX] = idx
        docs[f'users/{UID}'] = owner
    docs.update(extra_docs or {})
    FROZEN_US = now_us
    clock_now = 1000.0
    budget = ListReadBudget(deadline_monotonic=clock_now + remaining_s, max_documents=max_docs, clock=lambda: clock_now)
    error, allowed = None, []
    try:
        allowed = sorted(rv.suggestable_ids(UID, firestore_client=Client(docs), read_budget=budget))
    except ListReadBudgetExhausted:
        error = 'exhausted'
    except Exception as exc:  # suggestable_ids raised: filter_segments answers set()
        error = 'raised:' + type(exc).__name__
    FROZEN_US = NOW_US
    CASES.append(
        {
            'name': name,
            'now_us': now_us,
            'max_documents': max_docs,
            'remaining_s': remaining_s,
            'docs': {path.removeprefix(f'users/{UID}').lstrip('/'): enc(doc) for path, doc in docs.items()},
            'allowed': allowed,
            'error': error,
            'charged': budget.docs_scanned,
        }
    )


def boundary_owners(profile):
    """Owner embeddings whose cosine with the profile's vector sits at 0.5 +/- delta."""
    p = np.array(pools.unit(np.average([pools.unit(e['vector']) for e in profile['entries']], axis=0, weights=[
        2 ** (-(NOW - e['at']) / pools.HALF_LIFE_SECONDS) for e in profile['entries']])))
    rng = np.random.default_rng(11)
    r = rng.standard_normal(pools.DIM)
    r -= (r @ p) * p
    r /= np.linalg.norm(r)
    out = {}
    for delta in (1e-6, 1e-9, 1e-12):
        for sign, label in ((1, 'p'), (-1, 'm')):
            c = 0.5 + sign * delta
            out[f'{label}{delta:.0e}'] = (c * p + math.sqrt(1 - c * c) * r).tolist()
    return out


def build_cases():
    owner = {'speaker_embedding': OWNER}
    case('owner_missing', None)
    case('owner_empty_doc', {})
    case('not_retained_private_sync_false', {**owner, 'private_cloud_sync_enabled': False}, {'v1': seal('v1', recurring(1))})
    case('not_retained_save_other_false', {**owner, 'save_other_voice_profiles': False}, {'v1': seal('v1', recurring(1))})
    case('not_retained_flag_int', {**owner, 'private_cloud_sync_enabled': 1}, {'v1': seal('v1', recurring(1))})
    case('retained_explicit_true', {**owner, 'private_cloud_sync_enabled': True, 'save_other_voice_profiles': True}, {'v1': seal('v1', recurring(1))})
    case('index_absent', owner)
    for label, falsy in (('zero', 0), ('empty_string', ''), ('empty_list', []), ('null', None), ('false', False)):
        case(f'index_falsy_{label}', owner, index=falsy)
    case('index_not_map', owner, index=['v1'])
    case('index_string', owner, index='v1')
    # _index raises before any profile read; 25 is allowed and reads every profile document.
    case('index_26_error', owner, index={f'v{i:02d}': '0' * 64 for i in range(26)})
    many = {f'v{i:02d}': ('raw-doc', {'sealed': 'QUFB'}, '0' * 64) for i in range(1, 25)}
    case('index_25_reads_all', owner, {'v00': seal('v00', recurring(0)), **many})
    case('allowed_recurring', owner, {'v1': seal('v1', recurring(1))})
    case('allowed_bound', owner, {'v1': seal('v1', recurring(1, state='bound', bound_person_id='p1', bound_conversation_id='c1'))})
    case('rejected_profile', owner, {'v1': seal('v1', recurring(1, state='rejected'))})
    case('candidate_two_conversations', owner, {'v1': seal('v1', recurring(1, state='candidate'))})
    case('unknown_state', owner, {'v1': seal('v1', recurring(1, state='retired'))})
    single = {'state': 'recurring', 'entries': [entry(1, 'c1')]}
    case('single_conversation_demoted', owner, {'v1': seal('v1', single)})
    one_stale = {'state': 'bound', 'entries': [entry(1, 'c1'), entry(2, 'c2', age_s=91 * DAY)]}
    case('demoted_after_expiry', owner, {'v1': seal('v1', one_stale)})
    case('model_mismatch', owner, {'v1': seal('v1', recurring(1), model='other-model:v1')})
    case('version_2', owner, {'v1': seal('v1', recurring(1), v=2)})
    case('version_true', owner, {'v1': seal('v1', recurring(1), v=True)})
    case('version_float_one', owner, {'v1': seal('v1', recurring(1), v=1.0)})
    case('version_string', owner, {'v1': seal('v1', recurring(1), v='1')})
    big = Repeat('A', 128 * 1024 + 1)
    case('blob_over_128k', owner, {'v1': ('raw-doc', {'sealed': big}, token(big))})
    case('pool_token_mismatch', owner, {'v1': ('raw-doc', {'sealed': seal('v1', recurring(1))}, '0' * 64)})
    case('profile_doc_missing', owner, {'v1': ('raw-doc', None, token(seal('v1', recurring(1))))})
    case('sealed_not_string', owner, {'v1': ('raw-doc', {'sealed': 7}, None)})
    case('sealed_empty_token_null', owner, {'v1': ('raw-doc', {'sealed': ''}, None)})
    good = seal('v1', recurring(1))
    raw = bytearray(base64.b64decode(good))
    raw[-1] ^= 1
    tampered = base64.b64encode(bytes(raw)).decode()
    case('tampered_envelope', owner, {'v1': tampered})
    case('foreign_aad_voice_id', owner, {'v1': seal('v1', recurring(1), aad_vid='v2')})
    case('not_base64', owner, {'v1': 'not*base64'})
    odd = 'v<é" \U0001f600'
    case('non_ascii_voice_id', owner, {odd: seal(odd, recurring(1))})
    case('entries_zero', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': []})})
    five = {'state': 'recurring', 'entries': [entry(i, f'c{i}', age_s=(i + 1) * DAY) for i in range(5)]}
    six = {'state': 'recurring', 'entries': [entry(i, f'c{i}', age_s=(i + 1) * DAY) for i in range(6)]}
    case('entries_five', owner, {'v1': seal('v1', five)})
    case('entries_six', owner, {'v1': seal('v1', six)})
    dup = {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c1')]}
    case('duplicate_conversation_ids', owner, {'v1': seal('v1', dup)})
    case('entry_not_object', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), 'c2']})})
    case('conversation_id_not_string', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), {**entry(2, 'c2'), 'conversation_id': 2}]})})
    case('at_string', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), {**entry(2, 'c2'), 'at': 'x'}]})})
    case('at_bool', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2'), {**entry(3, 'c3'), 'at': True}]})})
    case('at_int', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), {**entry(2, 'c2'), 'at': int(NOW) - DAY}]})})
    case('at_int_overflow_error', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), {**entry(2, 'c2'), 'at': 10**400}]})})
    case('at_float_overflow', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2'), {**entry(3, 'c3'), 'at': float('inf')}]}, allow_nan=True)})
    case('at_nan_one_of_three', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2'), {**entry(3, 'c3'), 'at': float('nan')}]}, allow_nan=True)})
    for dim in (255, 257):
        bad = {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2', vector=ivec(2, dim))]}
        case(f'entry_dim_{dim}', owner, {'v1': seal('v1', bad)})
    for label, value in (('nan', float('nan')), ('inf', float('inf'))):
        vec = ivec(2)
        vec[7] = value
        bad = {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2', vector=vec)]}
        case(f'entry_vector_{label}', owner, {'v1': seal('v1', bad, allow_nan=True)})
    mixed = ivec(2)
    mixed[3], mixed[4] = True, 2.5
    case('entry_vector_bool_and_float', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2', vector=mixed)]})})
    strs = [str(x) for x in ivec(2)]
    strs[5] = ' 1_5 '
    case('entry_vector_strings', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2', vector=strs)]})})
    hexs = [str(x) for x in ivec(2)]
    hexs[5] = '0x10'
    case('entry_vector_hex_string', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2', vector=hexs)]})})
    nested = ivec(2)
    nested[0] = [1]
    case('entry_vector_nested', owner, {'v1': seal('v1', {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(2, 'c2', vector=nested)]})})
    case('not_json', owner, {'v1': seal_raw('v1', '{"v":1,')})
    case('json_list', owner, {'v1': seal_raw('v1', '[1]')})
    case('json_trailing_data', owner, {'v1': seal_raw('v1', json.dumps({'v': 1, 'model': pools.MODEL, **recurring(1)}) + ' x')})
    base = json.dumps({'v': 1, 'model': pools.MODEL, **recurring(1), 'x': 1}, separators=(',', ':'))
    assert '"x":1' in base
    case('json_neg_nan_token', owner, {'v1': seal_raw('v1', base.replace('"x":1', '"x":-NaN'))})
    case('json_nan_token_extra', owner, {'v1': seal_raw('v1', base.replace('"x":1', '"x":NaN'))})
    case('json_spaced_neg_infinity', owner, {'v1': seal_raw('v1', base.replace('"x":1', '"x":- Infinity'))})
    case('json_utf8_bom', owner, {'v1': seal_raw('v1', '\ufeff' + base)})
    case('json_neg_infinity_extra', owner, {'v1': seal_raw('v1', json.dumps({'v': 1, 'model': pools.MODEL, **recurring(1), 'x': float('-inf')}))})
    case('json_nan_in_string', owner, {'v1': seal('v1', recurring(1, note='NaN Infinity -Infinity'))})
    case('json_duplicate_key_last_wins', owner, {'v1': seal_raw('v1', json.dumps({'v': 1, 'model': pools.MODEL, **recurring(1)})[:-1] + ',"state":"rejected"}')})
    # Owner embedding.
    no_emb = {'private_cloud_sync_enabled': True}
    case('owner_embedding_missing', no_emb, {'v1': seal('v1', recurring(1))})
    for label, value in (('nan', float('nan')), ('inf', float('inf'))):
        emb = [float(x) for x in OWNER]
        emb[9] = value
        case(f'owner_embedding_{label}', {'speaker_embedding': emb}, {'v1': seal('v1', recurring(1))})
    case('owner_embedding_floats', {'speaker_embedding': [x * 0.25 for x in OWNER]}, {'v1': seal('v1', recurring(1))})
    case('owner_embedding_dim_255', {'speaker_embedding': OWNER[:255]}, {'v1': seal('v1', recurring(1))})
    case('owner_embedding_strings', {'speaker_embedding': [str(x) for x in OWNER]}, {'v1': seal('v1', recurring(1))})
    case('owner_embedding_not_list', {'speaker_embedding': 'abc'}, {'v1': seal('v1', recurring(1))})
    case('owner_embedding_bytes', {'speaker_embedding': b'\x00\x01'}, {'v1': seal('v1', recurring(1))})
    case('owner_too_close', {'speaker_embedding': ivec(1)}, {'v1': seal('v1', recurring(1)), 'v2': seal('v2', recurring(5))})
    # Ages and the candidate window.
    for label, age_us in (('zero', 0), ('future_1us', -1), ('max_age', 90 * DAY * 10**6), ('max_age_plus_1us', 90 * DAY * 10**6 + 1)):
        at = (NOW_US - age_us) / 1e6
        prof = {'state': 'recurring', 'entries': [entry(1, 'c1'), {**entry(2, 'c2'), 'at': at}]}
        case(f'age_{label}', owner, {'v1': seal('v1', prof)})
    for label, age_us in (('minus_1us', 30 * DAY * 10**6 - 1), ('exact', 30 * DAY * 10**6), ('plus_1us', 30 * DAY * 10**6 + 1)):
        at = (NOW_US - age_us) / 1e6
        for state in ('candidate', 'recurring'):
            prof = {'state': state, 'entries': [{**entry(1, 'c1'), 'at': at}, entry(2, 'c2')]}
            case(f'candidate_age_{label}_{state}', owner, {'v1': seal('v1', prof)})
    # Norm floor 1e-8 on an entry vector.
    norms = {}
    for label, scale in (('below', 1e-8 * (1 - 1e-6)), ('above', 1e-8 * (1 + 1e-6)), ('below_1e-12', 1e-8 * (1 - 1e-12)), ('above_1e-12', 1e-8 * (1 + 1e-12))):
        tiny = [0] * pools.DIM
        tiny[0] = scale
        prof = {'state': 'recurring', 'entries': [entry(1, 'c1'), entry(3, 'c2', vector=tiny)]}
        norms[f'n_{label}'] = seal(f'n_{label}', prof)
    case('entry_norm_floor', owner, norms)
    cancel = ivec(4)
    opposite = {'state': 'recurring', 'entries': [entry(4, 'c1', age_s=DAY, vector=cancel), entry(4, 'c2', age_s=DAY, vector=[-x for x in cancel])]}
    case('opposite_entries_cancel', owner, {'v1': seal('v1', opposite)})
    # Owner distance at the 0.5 boundary.
    prof = {'state': 'recurring', 'entries': [entry(6, 'c1', age_s=3 * DAY), entry(7, 'c2', age_s=40 * DAY)]}
    blob = seal('v1', prof)
    for label, emb in boundary_owners(prof).items():
        case(f'owner_distance_{label}', {'speaker_embedding': emb}, {'v1': blob})
    # Budget: reads are charged +1 per existing document; exhaustion raises.
    three = {f'v{i}': seal(f'v{i}', recurring(i)) for i in range(3)}
    case('budget_charge_counts_existing_only', owner, {**three, 'gone': ('raw-doc', None, '0' * 64)})
    case('budget_documents_exhausted', owner, three, max_docs=3)
    case('budget_documents_exact', owner, three, max_docs=4)
    case('budget_deadline_before_read', owner, three, remaining_s=0.05)
    case('budget_deadline_room', owner, three, remaining_s=0.051)
    case('budget_deadline_spent_owner_missing', None, remaining_s=0.0)


# ---- Weights and random profiles. ----


def cr_exp2(x):
    return float((Decimal(x) * LN2).exp())


class SplitMix:
    def __init__(self, seed):
        self.state = seed

    def next(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
        return z ^ (z >> 31)

    def uniform(self):
        return (self.next() >> 11) * 2.0**-53

    def vec(self):
        return [2.0 * self.uniform() - 1.0 for _ in range(pools.DIM)]


def seq_unit(v):
    s = 0.0
    for x in v:
        s += x * x
    n = math.sqrt(s)
    return None if n < 1e-8 else [x / n for x in v]


def seq_cosine(entries, now, owner):
    units = [seq_unit(e['vector']) for e in entries]
    w = [cr_exp2(-(now - e['at']) / pools.HALF_LIFE_SECONDS) for e in entries]
    sw = 0.0
    for x in w:
        sw += x
    avg = []
    for d in range(pools.DIM):
        s = units[0][d] * w[0]
        for u, x in zip(units[1:], w[1:]):
            s += u[d] * x
        avg.append(s / sw)
    v = seq_unit(seq_unit(avg))
    o = seq_unit(owner)
    s = 0.0
    for a, b in zip(v, o):
        s += a * b
    return s


def random_profiles(seed, count):
    rng = SplitMix(seed)
    out = []
    worst = 0.0
    for _ in range(count):
        owner = rng.vec()
        n = 1 + rng.next() % 5
        entries = [{'vector': rng.vec(), 'at': NOW - rng.uniform() * 80 * DAY} for _ in range(n)]
        v = pools.unit(
            np.average(
                [pools.unit(e['vector']) for e in entries],
                axis=0,
                weights=[2 ** (-(NOW - e['at']) / pools.HALF_LIFE_SECONDS) for e in entries],
            )
        )
        cos_np = float(pools.unit(v) @ pools.unit(owner))
        cos_seq = seq_cosine(entries, NOW, owner)
        worst = max(worst, abs(cos_np - cos_seq))
        out.append([repr(cos_np), repr(cos_seq)])
    print(f'random: {count} profiles, max |numpy - sequential| {worst:.3e}', file=sys.stderr)
    return out


def weights(seed, count):
    """Correctly rounded 2 ** x for SplitMix-drawn ages; [index, Python's own] where it differs."""
    rng = SplitMix(seed)
    out, differs = [], []
    for i in range(count):
        x = -(NOW - (NOW - rng.uniform() * 90 * DAY)) / pools.HALF_LIFE_SECONDS
        py, cr = 2**x, cr_exp2(x)
        if py != cr:
            differs.append([i, py.hex()])
        out.append(cr.hex())
    print(f'weights: {count}, this Python misrounds {len(differs)}', file=sys.stderr)
    return out, differs


def main():
    if not os.environ.get('ENCRYPTION_SECRET', '').startswith('omi-synthetic-test-secret'):
        sys.exit('use the synthetic ENCRYPTION_SECRET in the docstring')
    build_cases()
    global WEIGHTS, DIFFERS
    WEIGHTS, DIFFERS = weights(9191, 3000)
    doc = {
        'generator': 'gen_vectors.py',
        'numpy': np.__version__,
        'secret': os.environ['ENCRYPTION_SECRET'],
        'uid': UID,
        'now_us': NOW_US,
        'platform': platform.platform(),
        'random_seed': 20261215,
        'weights_seed': 9191,
        'cases': CASES,
        'weights': WEIGHTS,
        'python_pow_differs': DIFFERS,
        'random': random_profiles(20261215, 2000),
    }
    with open(OUT, 'w') as f:
        f.write('{\n')
        items = list(doc.items())
        for i, (k, v) in enumerate(items):
            end = ',' if i < len(items) - 1 else ''
            if isinstance(v, list):
                f.write(f'{json.dumps(k)}: [\n')
                f.write(',\n'.join(json.dumps(x, separators=(',', ':'), ensure_ascii=True) for x in v))
                f.write(f'\n]{end}\n')
            else:
                f.write(f'{json.dumps(k)}: {json.dumps(v)}{end}\n')
        f.write('}\n')
    allowed = sum(1 for c in CASES if c['allowed'])
    print(f'cases: {len(CASES)} ({allowed} with a non-empty allowed set)', file=sys.stderr)


if __name__ == '__main__':
    main()
