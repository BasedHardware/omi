"""Read conversation creation and matching batch evidence at one Firestore read time."""

import bisect
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conversation_text_latency as report


def connection_args(parser):
    parser.add_argument("--project", required=True)
    parser.add_argument("--gcloud-configuration")
    parser.add_argument("--database", default="(default)", help="Firestore database ID that serves production")


class Snapshot(report.Firestore):
    def __init__(self, read_at, start, cutoff, *, project, configuration, database="(default)"):
        super().__init__(project, report.token_source(configuration), database=database)
        self.start = start
        self.cutoff = cutoff
        self.epoch = read_at
        self.read_at = report._iso(read_at)

    def _post(self, url, body):
        return super()._post(url, {**body, "readTime": self.read_at})

    def conversation_rows(self, low, high, fields=None):
        """Rows created in the slice. ``fields`` replaces the readiness selection for another collector."""
        q = {
            "from": [{"collectionId": "conversations", "allDescendants": True}],
            "where": report._all_of(
                report._field_filter("created_at", "GREATER_THAN_OR_EQUAL", {"timestampValue": report._iso(low)}),
                report._field_filter("created_at", "LESS_THAN", {"timestampValue": report._iso(high)}),
            ),
            "orderBy": [{"field": {"fieldPath": k}, "direction": "ASCENDING"} for k in ("created_at", "id")],
            "select": {"fields": [{"fieldPath": k} for k in fields or (*report.CONVERSATION_FIELDS, "source")]},
            "limit": report.PAGE,
        }
        response = self._post(self.base + ":runQuery", {"structuredQuery": q})
        docs = [item["document"] for item in response if "document" in item]
        if any("error" in item for item in response):
            raise RuntimeError("Firestore returned an error in the conversation scan")
        if len(docs) == report.PAGE:
            middle = (low + high) // 2
            if middle <= low:
                raise RuntimeError("Unpageable one-second time slice")
            yield from self.conversation_rows(low, middle, fields)
            yield from self.conversation_rows(middle, high, fields)
            return
        for doc in docs:
            parts = doc["name"].split("/documents/", 1)[1].split("/")
            if len(parts) != 4 or parts[0] != "users":
                continue
            fields = {k: report.decode_value(v) for k, v in doc.get("fields", {}).items()}
            yield parts[1], parts[3], fields, report.parse_time(doc["createTime"])

    def scan_slice(self, bounds, buckets, *, latencies=False):
        """Return raw elapsed seconds instead of threshold counts when building latency distributions."""
        old_counts = defaultdict(list if latencies else Counter)
        listed = []
        for uid, cid, row, created in self.conversation_rows(*bounds):
            finish = report.parse_time(row.get("finished_at"))
            if finish is None or not self.start <= finish < self.cutoff:
                continue
            row_early = created - finish <= report.TARGET_SECONDS
            if not row.get("discarded") and row.get("source") != "desktop":
                periods = buckets(finish)
                for period in periods:
                    if latencies:
                        old_counts[(period, uid)].append(max(0.0, created - finish))
                    else:
                        old_counts[(period, uid)].update(n=1, yes=int(round(created - finish) <= 300))
            if report.listed_conversation(row):
                conv = report.Conversation(
                    uid,
                    cid,
                    report.parse_time(row.get("started_at")) or finish,
                    finish,
                    tuple(row.get("v3_recording_ids") or ()),
                    report.parse_time(row.get("v3_speech_landed_at")),
                    created,
                )
                listed.append((conv, max(0.0, created - finish) if latencies else row_early))
        return old_counts, listed

    def score_account(self, item, collect):
        uid, conversations = item
        pieces = report.read_account_pieces(
            self, "batch_pipeline_prod_jobs", uid, min(c.started_at for c, _ in conversations) - 60
        )
        ordered = sorted(pieces, key=lambda p: p.captured_from)
        starts_by_piece = [p.captured_from for p in ordered]
        max_ends = []
        for piece in ordered:
            max_ends.append(max(piece.captured_until, max_ends[-1] if max_ends else float("-inf")))

        def overlapping(c):
            lo = bisect.bisect_right(max_ends, c.started_at - 2)
            hi = bisect.bisect_left(starts_by_piece, c.finished_at + 2)
            return [p for p in ordered[lo:hi] if report.captured_within(p, c)]

        candidates = [overlapping(c) for c, _ in conversations]
        ids = sorted({p.unit_id for matched in candidates for p in matched if not p.refusal})
        results = {}
        for index in range(0, len(ids), 100):
            results.update(
                self.batch_get("batch_pipeline_prod_results", ids[index : index + 100], report.RESULT_FIELDS)
            )
        enriched = {p.unit_id: report.with_text_times(p, results.get(p.unit_id)) for p in pieces}
        # classify uses admission order for ties. Audio outside the capture window only affects diagnostics.
        order = {p.unit_id: i for i, p in enumerate(pieces)}
        counts = defaultdict(Counter)
        for (c, row_yes), matched in zip(conversations, candidates):
            local = [enriched[p.unit_id] for p in sorted(matched, key=lambda p: order[p.unit_id])]
            outcome = report.classify(c, local, read_at=self.epoch)
            collect(counts, c, row_yes, outcome, local)
        return uid, counts
