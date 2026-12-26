"""Shape replay for a poll wave: which requests its URL-map rule sends to apid, and whether Go
serves each of them on request shape alone.

    gcloud logging read '<GET filter for the wave path>' --format='value(httpRequest.requestUrl)' \
      | python3 -I poll_replay.py --wave P1

For each URL: (i) urlmap.resolve on a route-mode matcher that holds only the wave's rule over the
backend default (an `unverified` reading counts as reaching apid); (ii) Go's own request-shape
decision for the route, mirrored from backend-go/internal/api/conversations (lane/apid-conv-home,
#28710): list.go decodeList and queryValue, adapters/conversationviews/capture.go listPage and
readmodel/pagefill/pagefill.go for P1; unit.go detailShape and decodeDetail for P2 and D1 (#28744). Request
headers are not in the load-balancer log, so header-only refusals (X-Omi-Home-List-Transcript with
indexed list reads, X-Omi-Recording-Detail on plain reads) are not replayed; P1's backend precondition holds them off.

Prints only aggregates: counts, and for any URL the rule may send to Go that Go would not serve
on shape, its shape signature (parameter names and value classes; no ids or free-text values).
"""
import argparse, collections, json, re, sys
from pathlib import Path
from urllib.parse import urlsplit, unquote_plus

sys.path.insert(0, str(Path(__file__).parent))
import urlmap  # noqa: E402
import wave_plan  # noqa: E402

APID, PY = 'apid', 'backend'
INT = re.compile(r'[+-]?[0-9]+')  # strconv.Atoi
BOOL = {'1', 'true', 't', 'yes', 'y', 'on', '0', 'false', 'f', 'no', 'n', 'off'}  # list.go queryBool
RFC3339 = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)')
NAIVE = re.compile(r'\d{4}-\d\d-\d\d([T ]\d\d:\d\d:\d\d)?')
# GET /v1/conversations/<literal> routes apid mounts beside {conversation_id} (conversations unit,
# lane/apid-conv-home): Go's router sends these to their own handler, not the detail read.
LITERALS = {'count', 'hidden-noise-counts', 'live'}


def go_query(raw):
    """net/http Request.URL.Query(): split on '&', a pair with ';' or a bad escape is dropped,
    '+' is a space, %XX decoded; every value of a repeated name kept in order."""
    out, dropped = {}, False
    for pair in raw.split('&'):
        if not pair:
            continue
        if ';' in pair or re.search(r'%(?![0-9a-fA-F]{2})', pair):
            dropped = True
            continue
        k, _, v = pair.partition('=')
        out.setdefault(unquote_plus(k), []).append(unquote_plus(v))
    return out, dropped


def last(q, name):
    v = q.get(name)
    return (v[-1], True) if v else ('', False)  # list.go queryValue: last value


def go_list(q):
    """decodeList (list.go:103-156) then Store.listPage (capture.go:174-181) and pagefill
    (pagefill.go:185-186): 'served', 'go_400', or the ErrUnsupported reason."""
    lim, has = last(q, 'limit')
    bad = has and not (INT.fullmatch(lim) and 1 <= int(lim) <= 1000)
    off, has_off = last(q, 'offset')
    bad |= has_off and not (INT.fullmatch(off) and int(off) >= 0)
    for b in ('include_discarded', 'starred'):
        v, h = last(q, b)
        bad |= h and v.lower() not in BOOL
    offset_tz = False
    for d in ('start_date', 'end_date'):
        v, h = last(q, d)
        if h:
            if RFC3339.fullmatch(v):
                offset_tz |= not (v.endswith('Z') or v.endswith('+00:00') or v.endswith('-00:00'))
            elif not NAIVE.fullmatch(v):
                bad = True
    if bad:
        return 'query_invalid'
    if offset_tz:
        return 'date_offset'
    statuses = last(q, 'statuses')[0] or 'processing,completed'
    parts = statuses.split(',')
    sources = [s.strip() for s in last(q, 'sources')[0].split(',') if s.strip()]
    if (len(sources) > 1 and sum(1 for p in parts if p.strip()) > 1) or len(parts) > 20 or len(sources) > 20:
        return 'go_400'
    if has_off and int(off) > 0:
        return 'unsupported_shape(offset>0)'
    return 'served'


def go_detail(q, recording_detail=None):
    """decodeDetail / detailShape (unit.go, #28744)."""
    v, h = last(q, 'include_discarded')
    if h and v.lower() not in BOOL:
        return 'go_422'
    poll = q.get('status_poll', [])
    if ('include_translations' in q or 'translation_cursor' in q or
            (poll != ['1'] if poll else recording_detail == '1')):
        return 'conversation_projection_unavailable(shape)'
    return 'served_source' if 'source' in q else 'served'


def vclass(name, values):
    known = {'statuses': {'in_progress', 'processing,completed', 'completed', 'processing', ''},
             'limit': {'1', '10', '20', '25', '50', '100'}, 'status_poll': {'0', '1', 'true', ''},
             'offset': {'0'}, 'include_discarded': {'true', 'false'}}
    out = []
    for v in values:
        out.append(v if v in known.get(name, ()) else ('int' if INT.fullmatch(v) else 'other'))
    return name + '=' + '|'.join(out)


def replay(lines, name):
    w = wave_plan.wave(name)
    (route,) = w['routes']
    detail = '{' in route['pattern']
    rules = [{'priority': wave_plan.priority(name), 'service': APID, 'matchRules': urlmap.native_matches(wave_plan.routes(w))}]
    guard_matches = []
    if wave_plan.guards(w):
        guard = urlmap.guard_rule(wave_plan.guards(w), wave_plan.guard_priority(name), wave_plan.description(name), PY)
        rules.append(guard)
        guard_matches = guard['matchRules']
    if 'beforePollGuards' in w:
        early = wave_plan.before_poll_rule(w, PY)
        rules.append(early)
        guard_matches = guard_matches + early['matchRules']
    matcher = {'defaultService': PY, 'routeRules': rules}
    rows, table, bad = 0, collections.Counter(), collections.Counter()
    guarded = guarded_to_apid = guarded_wave_match = 0
    wave_only = {'defaultService': PY, 'routeRules': rules[:1]}
    for line in lines:
        url = line.strip()
        if not url:
            continue
        rows += 1
        parts = urlsplit(url)
        path, query = parts.path, parts.query
        seg = path.rsplit('/', 1)[-1]
        if detail:
            kind = seg if seg in LITERALS else 'id'
        else:
            kind = 'list'
        target_url = path + ('?' + query if query else '')
        p_, q_ = urlmap.split(target_url)
        if any(urlmap.match_rule_matches(g, 'GET', p_, r) for r in urlmap.readings(q_) for g in guard_matches):
            # Per row: a request a guard selects never reaches apid, under any reading.
            guarded += 1
            guarded_wave_match += urlmap.resolve(wave_only, 'GET', target_url) != {'service': PY}
            guarded_to_apid += any(t != {'service': PY} for t in urlmap.resolve_all(matcher, 'GET', target_url))
        rule = urlmap.resolve(matcher, 'GET', target_url)
        rule = 'apid' if rule == {'service': APID} else ('backend' if rule == {'service': PY} else 'unverified')
        q, dropped = go_query(query)
        go = (go_detail(q) if detail else go_list(q)) if kind in ('list', 'id') else f'literal:{kind}'
        table[(rule, go, 'dropped_pair' if dropped else '')] += 1
        if rule != 'backend' and not go.startswith('served'):
            bad[' '.join(sorted(vclass(k, v) for k, v in q.items())) + f' [{kind}]'] += 1
    return {'wave': name, 'rows': rows, 'table': {'|'.join(k).rstrip('|'): v for k, v in sorted(table.items())},
            'rule_to_go_but_go_refuses': sum(bad.values()), 'refused_shapes': dict(bad.most_common(50)),
            'guarded': guarded, 'guarded_also_matching_the_wave_rule': guarded_wave_match,
            'guarded_reaching_apid': guarded_to_apid}


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    a.add_argument('--wave', required=True)
    print(json.dumps(replay(sys.stdin, a.parse_args().wave), indent=1))
