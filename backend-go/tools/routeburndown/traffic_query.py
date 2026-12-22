"""Print the one aggregate BigQuery query behind TRAFFIC.csv, for a fixed 24 h window.

  python3 traffic_query.py PYTHON.json --end 2026-12-15T03:51:17Z > query.sql
  source ~/.local/bin/gcp-agent-env.sh ro-prod   # its own line
  bq query --use_legacy_sql=false --format=csv --max_rows=100000 < query.sql > traffic.csv

Requests on the five Python services are grouped by service, method and collapsed path template
(each identifier-like segment becomes `{id}`; `bp_…` becomes `{bp}`; KB
apid-first-write-wave-2026-12-15.md section 1). BigQuery then matches every class to the first
Python route, in Starlette order, whose template matches it: strictly, then with `{id}`
standing for a literal segment the collapse hid. A matched class is read out under the Python
template only, with its exact count however small. An unmatched class is read out only with
at least 50 requests; the rest fold into one `(unmatched classes under 50)` row per service and
method, so no identifier the collapse missed leaves BigQuery. Counts and templates only.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

SERVICES = ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration', 'backend-listen')

QUERY = """WITH r AS (
  SELECT resource.labels.service_name AS service,
         httpRequest.requestMethod AS method,
         REGEXP_EXTRACT(httpRequest.requestUrl, r'^[a-z]+://[^/]+(/[^?#]*)') AS path,
         httpRequest.latency AS latency,
         httpRequest.status AS status
  FROM `based-hardware.cloud_run_logs.run_googleapis_com_requests_*`
  WHERE _TABLE_SUFFIX IN ({suffixes})
    AND timestamp >= TIMESTAMP('{start}') AND timestamp < TIMESTAMP('{end}')
    AND resource.labels.service_name IN ({services})
), t AS (
  SELECT service, method, latency, status,
    IFNULL(ARRAY_TO_STRING(ARRAY(
      SELECT CASE
        WHEN REGEXP_CONTAINS(s, r'^[0-9a-fA-F]{{8}}-[0-9a-fA-F]{{4}}-[0-9a-fA-F]{{4}}-[0-9a-fA-F]{{4}}-[0-9a-fA-F]{{12}}$') THEN '{{id}}'
        WHEN REGEXP_CONTAINS(s, r'^[0-9]+$') THEN '{{id}}'
        WHEN STARTS_WITH(s, 'bp_') THEN '{{bp}}'
        WHEN REGEXP_CONTAINS(s, r'[@%:=+]') THEN '{{id}}'
        WHEN LENGTH(s) >= 12 AND REGEXP_CONTAINS(s, r'[0-9]') THEN '{{id}}'
        WHEN LENGTH(s) >= 16 AND REGEXP_CONTAINS(s, r'[a-z]') AND REGEXP_CONTAINS(s, r'[A-Z]') THEN '{{id}}'
        WHEN LENGTH(s) >= 28 THEN '{{id}}'
        ELSE s END
      FROM UNNEST(SPLIT(path, '/')) AS s WITH OFFSET o ORDER BY o), '/'), '(none)') AS template
  FROM r
), g AS (
  SELECT service, method, template, COUNT(*) AS requests, SUM(latency) AS seconds,
         COUNTIF(status BETWEEN 200 AND 299) AS s2xx, COUNTIF(status = 404) AS s404, COUNTIF(status = 409) AS s409,
         COUNTIF(status = 429) AS s429, COUNTIF(status = 503) AS s503, COUNTIF(status >= 500) AS s5xx
  FROM t
  GROUP BY service, method, template
), routes AS (
  SELECT * FROM UNNEST([
{routes}
  ])
), strict_match AS (
  SELECT g.service, g.method, g.template, ARRAY_AGG(rt.tmpl ORDER BY rt.idx LIMIT 1)[OFFSET(0)] AS route
  FROM g JOIN routes rt ON rt.method = g.method AND REGEXP_CONTAINS(g.template, rt.strict_rx)
  GROUP BY 1, 2, 3
), relaxed_match AS (
  SELECT g.service, g.method, g.template, ARRAY_AGG(rt.tmpl ORDER BY rt.idx LIMIT 1)[OFFSET(0)] AS route
  FROM g JOIN routes rt ON rt.method = g.method AND REGEXP_CONTAINS(g.template, rt.relaxed_rx)
  GROUP BY 1, 2, 3
)
SELECT g.service, g.method,
       COALESCE(s.route, x.route, IF(g.requests >= 50, g.template, '(unmatched classes under 50)')) AS template,
       SUM(g.requests) AS requests, ROUND(SUM(g.seconds), 1) AS request_seconds,
       SUM(s2xx) AS s2xx, SUM(s404) AS s404, SUM(s409) AS s409, SUM(s429) AS s429, SUM(s503) AS s503, SUM(s5xx) AS s5xx
FROM g
LEFT JOIN strict_match s USING (service, method, template)
LEFT JOIN relaxed_match x USING (service, method, template)
GROUP BY 1, 2, 3
ORDER BY requests DESC
"""


def regexes(template: str) -> tuple[str, str]:
    """(strict, relaxed) RE2 patterns for a Starlette template; relaxed lets `{id}`/`{bp}` stand for a literal."""
    strict, relaxed = [], []
    for seg in template.split('/'):
        if seg.startswith('{'):
            part = '.+' if seg.endswith(':path}') else '[^/]+'
            strict.append(part)
            relaxed.append(part)
        else:
            lit = re.escape(seg)
            strict.append(lit)
            relaxed.append(f'(?:{lit}|\\{{id\\}}|\\{{bp\\}})' if seg else lit)
    return '^' + '/'.join(strict) + '$', '^' + '/'.join(relaxed) + '$'


def query(python: list[dict], end: datetime) -> str:
    start = end - timedelta(hours=24)
    rows = []
    for i, r in enumerate(python):
        strict, relaxed = regexes(r['path'])
        rows.append(
            f"    STRUCT({i} AS idx, '{r['method']}' AS method, r'{strict}' AS strict_rx, "
            f"r'{relaxed}' AS relaxed_rx, '{r['path']}' AS tmpl)"
        )
    suffixes = sorted({start.strftime('%Y%m%d'), end.strftime('%Y%m%d')})
    return QUERY.format(
        suffixes=', '.join(f"'{s}'" for s in suffixes),
        start=start.strftime('%Y-%m-%dT%H:%M:%SZ'),
        end=end.strftime('%Y-%m-%dT%H:%M:%SZ'),
        services=', '.join(f"'{s}'" for s in SERVICES),
        routes=',\n'.join(rows),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('python_routes', type=Path)
    parser.add_argument('--end', required=True, help='window end, UTC, e.g. 2026-12-15T03:51:17Z')
    args = parser.parse_args()
    end = datetime.strptime(args.end, '%Y-%m-%dT%H:%M:%SZ')
    routes = [r for r in json.loads(args.python_routes.read_text()) if "'" not in r['path']]
    print(query(routes, end))


if __name__ == '__main__':
    main()
