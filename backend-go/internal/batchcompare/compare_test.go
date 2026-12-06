package batchcompare

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

func goldenStream(t *testing.T) []Record {
	t.Helper()
	files, err := filepath.Glob("testdata/golden/*.events.json")
	if err != nil {
		t.Fatal(err)
	}
	var records []Record
	for _, file := range files {
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var rows []struct {
			Canonical string `json:"canonical"`
		}
		if err := json.Unmarshal(data, &rows); err != nil {
			t.Fatal(err)
		}
		for _, row := range rows {
			record, err := Decode([]byte(row.Canonical))
			if err != nil {
				t.Fatalf("decode golden: %v", err)
			}
			records = append(records, record)
		}
	}
	return records
}

func goStream(t *testing.T) []Record {
	t.Helper()
	result := goldenStream(t)
	for i := range result {
		result[i].Envelope.Side = "go"
		result[i].Envelope.Route = "go-all"
		result[i].Envelope.Emitter = GoReplayEmitter
	}
	return result
}

func TestComparatorMutations(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name, path string
		mutate     func([]Record)
	}{
		{"shared number", "/shared/sibling_count", func(r []Record) { r[0].Shared["sibling_count"] = 3 }},
		{"status", "/shared/status", func(r []Record) { r[23].Shared["status"] = "completed" }},
		{"reason", "/reason", func(r []Record) { r[19].Reason = nil }},
		{"issued rebound", "/issued/lease", func(r []Record) { r[10].Issued["lease"] = r[7].Issued["lease"] }},
		{"duration one millisecond", "/duration/retry_delay_s", func(r []Record) { r[8].Duration["retry_delay_s"] = "5.001" }},
		{"instant expiry", "/instant/expires_at", func(r []Record) { r[7].Instant["expires_at"] = "2026-01-02T12:02:00.001Z" }},
		{"digest", "/digest/result", func(r []Record) { r[10].Digest["result"] = strings.Repeat("e", 64) }},
		{"receipt dropped", "/issued/result", func(r []Record) { delete(r[10].Issued, "result") }},
		{"edit transcript", "/edit/transcript", func(r []Record) { r[17].Edit.Transcript = strings.Repeat("f", 64) }},
		{"edit segment order", "/edit/parts/0", func(r []Record) { slices.Reverse(r[17].Edit.Parts) }},
		{"speech one millisecond", "/shared/charged_s", func(r []Record) { r[22].Shared["charged_s"] = "2.126" }},
		{"extra paid call", "/paid", func(r []Record) { r[9].External = append(r[9].External, r[9].External[0]) }},
		{"extra late flag", "/shared/late", func(r []Record) { r[16].Shared["late"] = true }},
		{"unattributed write", "/evidence/unattributed_writes", func(r []Record) { r[5].Evidence["unattributed_writes"] = 1 }},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			left, right := goldenStream(t), goStream(t)
			test.mutate(right)
			report := Compare(left, right, NoRules{})
			if report.InputError || report.GateCount == 0 || !hasPath(report, test.path) {
				t.Fatalf("mutation escaped: %+v", report)
			}
		})
	}
}

func hasPath(report Report, path string) bool {
	return slices.ContainsFunc(report.Diffs, func(diff Diff) bool { return diff.Path == path }) ||
		slices.ContainsFunc(report.Findings, func(f Finding) bool {
			return f.Path == path && f.Label != "insufficient_evidence"
		})
}

func TestDecisionFirestoreEvidenceCannotHideAnOverage(t *testing.T) {
	t.Parallel()
	python, goRecords := goldenStream(t), goStream(t)
	python[0].Evidence["firestore"] = map[string]any{"reads": 20, "writes": 0}
	goRecords[0].Evidence["firestore"] = map[string]any{"reads": 22, "writes": 1}
	report := Compare(python, goRecords, NoRules{})
	if report.InputError || !hasPath(report, "/evidence/firestore/reads") || !hasPath(report, "/evidence/firestore/writes") {
		t.Fatalf("an outcome match hid a budget violation: %+v", report)
	}
	delete(python[0].Evidence, "firestore")
	report = Compare(python, goRecords, NoRules{})
	if report.InputError || !hasPath(report, "/evidence/firestore") {
		t.Fatalf("one-sided attribution was not reported: %+v", report)
	}
	goRecords[0].Evidence["firestore"] = map[string]any{"reads": 22}
	if report = Compare(python, goRecords, NoRules{}); !report.InputError {
		t.Fatalf("missing counter was accepted: %+v", report)
	}
}

func TestSwappedCommitsAndStrictCheckpoints(t *testing.T) {
	t.Parallel()
	left, right := goldenStream(t), goStream(t)
	for _, stream := range [][]Record{left, right} {
		stream[16].Shared["checkpoint"] = "initial"
	}
	pySecond, goSecond := left[16], right[16]
	pySecond.Key.Subject.ID, goSecond.Key.Subject.ID = "another-unit", "another-unit"
	pySecond.Key.Seq, goSecond.Key.Seq = 33, 33
	pySecond.Shared, goSecond.Shared = maps.Clone(left[16].Shared), maps.Clone(right[16].Shared)
	pySecond.Shared["log_sequence"], goSecond.Shared["log_sequence"] = 2, 1
	right[16].Shared["log_sequence"] = 2
	pySecond.Shared["checkpoint"], goSecond.Shared["checkpoint"] = "after-drain", "after-drain"
	report := Compare(append(left, pySecond), append(right, goSecond), NoRules{})
	if report.InputError || report.GateCount != 2 {
		t.Fatalf("swapped commits: %+v", report)
	}
}

func TestSyntheticSameImplementation(t *testing.T) {
	t.Parallel()
	for _, load := range []func(*testing.T) []Record{goldenStream, goStream} {
		left, right := load(t), load(t)
		for i := range right {
			record := &right[i]
			for key, raw := range record.Issued {
				value := ""
				switch raw := raw.(type) {
				case string:
					value = raw
				case json.Number:
					value = raw.String()
				}
				record.Issued[key] = "alternate-token-" + value
			}
			for key, value := range record.Instant {
				instant, err := time.Parse(time.RFC3339Nano, value)
				if err != nil {
					t.Fatal(err)
				}
				record.Instant[key] = instant.Add(time.Hour).Format(time.RFC3339Nano)
			}
			record.Evidence[record.Envelope.Side] = map[string]any{"worker_id": "different", "workers": 9}
		}
		slices.Reverse(right)
		report := Compare(left, right, NoRules{})
		if report.InputError || report.GateCount != 0 || len(report.Diffs) != 0 {
			t.Fatalf("%s same-implementation parity failed: %+v", left[0].Envelope.Side, report)
		}
	}
}

func TestTokenRelationships(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name       string
		mutate     func([]Record)
		wantErrors bool
	}{
		{"number versus opaque token", func(r []Record) {
			r[7].Issued["lease"], r[8].Issued["lease"] = 91, 91
		}, false},
		{"use before issue", func(r []Record) { r[8].Key.Seq = 1 }, true},
		{"cross-subject issue", func(r []Record) {
			r[9].Key.Subject.ID = "different"
			r[9].Issued["lease"] = r[7].Issued["lease"]
		}, true},
		{"same lease reissued", func(r []Record) {
			r[9].Issued["lease"] = r[7].Issued["lease"]
		}, true},
		{"overlapping leases", func(r []Record) {
			delete(r[8].Issued, "lease")
			r[9].Instant["issued_at"] = "2026-01-02T12:01:00Z"
			r[9].Instant["expires_at"] = "2026-01-02T12:03:00Z"
		}, true},
		{"owner scope resets", func(r []Record) {
			r[9].Key.Owner = "different"
			r[9].Issued["lease"] = r[7].Issued["lease"]
			for _, offset := range []int{10, 11, 12, 13} {
				r[offset].Key.Owner = "different"
				r[offset].Issued["lease"] = r[9].Issued["lease"]
			}
		}, false},
		{"repeat returns first job", func(r []Record) { r[1].Issued["job"] = "another-job" }, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			records := goldenStream(t)
			test.mutate(records)
			_, findings := Normalize(records)
			got := slices.ContainsFunc(findings, func(f Finding) bool { return f.Label == "invalid_token_binding" })
			if got != test.wantErrors {
				t.Fatalf("token findings: %+v", findings)
			}
		})
	}
}

func TestClosedDecisionSchema(t *testing.T) {
	t.Parallel()
	base := goldenStream(t)[0]
	data, err := Encode(base)
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct{ old, changed string }{
		{`"schema":`, `"Schema":`},
		{`"schema":`, `"unknown":true,"schema":`},
		{`"schema":`, `"schema":"batch-decision/v1","schema":`},
		{`"schema":`, `"edits":null,"schema":`},
		{`"edit":null`, `"edit":{"unknown":true}`},
		{`"shared":{`, `"shared":{"unknown":1,`},
		{`"issued":{`, `"issued":{"outbox":"token",`},
		{`"accepted"`, `"new_disposition"`},
		{`"reason":null`, `"reason":"free text"`},
		{`"external":[]`, `"external":null`},
	} {
		raw := bytes.Replace(data, []byte(test.old), []byte(test.changed), 1)
		if _, err := Decode(raw); err == nil {
			t.Errorf("accepted %s", test.changed)
		}
	}
}

func TestDiffCore(t *testing.T) {
	t.Parallel()
	left := map[string]any{"a/~": nil, "large": json.Number("9007199254740992"), "array": []any{true}}
	right := map[string]any{"large": json.Number("9007199254740993"), "array": []any{true, nil}}
	var differences []fieldDifference
	compareObject(&differences, "", left, right)
	expected := []fieldDifference{{"/a~1~0", "missing_in_go"}, {"/array/1", "missing_in_python"}, {"/large", "different_value"}}
	if !slices.Equal(differences, expected) || !equalNumbers(json.Number("1.02e1"), json.Number("10.200")) {
		t.Fatalf("differences: %+v", differences)
	}
}

func TestOwnerDigestHKDF(t *testing.T) {
	t.Parallel()
	secret := []byte("fixture-only-key-material-32-bytes")
	key := hex.EncodeToString(OwnerDigestKey(secret, "replay-owner"))
	if key != "71d7b0916864be393720f818b48f84dde09d79cdeace3ab3c06c10c37f65b171" {
		t.Fatalf("HKDF: %s", key)
	}
	a, err := TranscriptDigest(secret, "replay-owner", []Segment{{Text: "sample", Start: "0", End: "1.0005"}})
	if err != nil {
		t.Fatal(err)
	}
	b, err := TranscriptDigest(secret, "replay-owner", []Segment{{Text: "sample", Start: "0.000", End: "1.000", Speaker: "SPEAKER_00"}})
	if err != nil || a != b {
		t.Fatalf("speaker and seconds normalization: %v", err)
	}
}

func TestDecimalSeconds(t *testing.T) {
	t.Parallel()
	for i, pair := range [][2]string{
		{"0.0005", "0.000"}, {"0.0015000", "0.002"}, {"0.0005001", "0.001"}, {"7.9996", "8.000"},
		{"20", "20.000"}, {"0.0025", "0.002"}, {"NaN", ""}, {"-0.001", ""}, {"2.0e1", ""},
	} {
		t.Run(strconv.Itoa(i), func(t *testing.T) {
			t.Parallel()
			got, err := FormatSeconds(pair[0])
			if got != pair[1] || (err == nil) != (pair[1] != "") {
				t.Fatalf("%s gave %s, %v", pair[0], got, err)
			}
		})
	}
}

func TestOwnerTokensFollowUnitCaptureOrder(t *testing.T) {
	t.Parallel()
	const earlier = "2026-01-02T10:00:00Z"
	const later = "2026-01-02T10:01:00Z"
	a, z := goldenStream(t)[3], goldenStream(t)[3]
	holdA, holdZ := goldenStream(t)[27], goldenStream(t)[27]
	a.Key.Subject.ID, holdA.Key.Subject.ID = "a", "a"
	z.Key.Subject.ID, holdZ.Key.Subject.ID = "z", "z"
	a.Instant["capture_at"], z.Instant["capture_at"] = later, earlier
	holdA.Issued["allowance"], holdZ.Issued["allowance"] = "late-hold", "early-hold"
	normalized, findings := Normalize([]Record{holdA, a, holdZ, z})
	if len(findings) != 0 || normalized[1].Issued["allowance"] != "allowance#1" ||
		normalized[1].Key.Subject.ID != "z" || normalized[3].Issued["allowance"] != "allowance#2" {
		t.Fatalf("owner allowance issuance: %+v; %+v", normalized, findings)
	}
}

func TestConversationPatchMembershipKeepsMissingFieldsStrict(t *testing.T) {
	t.Parallel()
	var got []fieldDifference
	compareValue(&got, "/edit/fields_set", []any{"status", "transcript_segments"}, []any{"started_at", "transcript_segments", "status"})
	want := []fieldDifference{{"/edit/fields_set", "missing_in_python"}}
	if !slices.Equal(got, want) || StrictClass("projection_part", got[0].path) != "S-edit" {
		t.Fatalf("patch differences = %v, want %v", got, want)
	}
}
