package batchcompare

import (
	"cmp"
	"slices"
	"strings"
)

// StrictClass classifies a difference at an exact boundary and JSON Pointer.
// An empty return is internal. A record omission at a strict boundary is
// itself strict even when the emitter has omitted its payload.
func StrictClass(boundary, path string) string {
	if path == "" {
		switch boundary {
		case "intake", "status_view", "upload_complete":
			return "S-status"
		case "merge_commit":
			return "S-order"
		case "usage_commit":
			return "S-speech"
		}
	}
	switch {
	case atPath(path, "/edit"), atPath(path, "/digest/transcript"):
		return "S-edit"
	case path == "/paid":
		return "S-paid"
	case atPath(path, "/shared/charged_s"), atPath(path, "/shared/measured_s"):
		return "S-speech"
	case atPath(path, "/shared/checkpoint"):
		return "S-order"
	case atPath(path, "/shared/log_sequence"), atPath(path, "/shared/predecessor"), atPath(path, "/shared/late"),
		atPath(path, "/shared/watermark"), atPath(path, "/shared/part_ids"), atPath(path, "/shared/order_key"),
		atPath(path, "/shared/release_index"):
		return "S-order"
	case strictStatusPath(boundary, path):
		return "S-status"
	default:
		return ""
	}
}

func strictStatusPath(boundary, path string) bool {
	if oneOf("intake upload_complete status_view", boundary) {
		return path == "/disposition" || path == "/reason" || path == "/issued/job" ||
			path == "/shared/status" || path == "/shared/poll_class" || path == "/shared/completion_state" ||
			path == "/duration/poll_after_s"
	}
	return false
}

func atPath(path, parent string) bool {
	return path == parent || strings.HasPrefix(path, parent+"/")
}

// InternalMatchPath only admits exact schema leaves and explicitly scoped
// whole-record matches. Prefix matching would let a rule capture new fields.
func InternalMatchPath(name, path string) bool {
	spec := boundary(name)
	if spec.subject == "" || StrictClass(name, path) != "" {
		return false
	}
	if path == "" || path == "/reason" || path == "/disposition" {
		return true
	}
	switch {
	case strings.HasPrefix(path, "/shared/"):
		return sharedType(spec, strings.TrimPrefix(path, "/shared/")) != ""
	case strings.HasPrefix(path, "/issued/"):
		return oneOf(spec.issued, strings.TrimPrefix(path, "/issued/"))
	case strings.HasPrefix(path, "/duration/"):
		return oneOf(spec.durations, strings.TrimPrefix(path, "/duration/"))
	default:
		return false
	}
}

func isPaid(op string) bool {
	return oneOf("stt_submit stt_recover llm_call", op)
}

type paidKey struct {
	caseName, owner, checkpoint string
	op, service, target, audio  string
	start, end                  string
}

func paidCounts(records []Record) map[paidKey]int {
	counts := make(map[paidKey]int)
	for _, record := range records {
		for _, call := range record.External {
			if isPaid(call.Op) {
				counts[paidAddress(record, call)]++
			}
		}
	}
	return counts
}

func paidAddress(record Record, call External) paidKey {
	checkpoint, _ := stringField(record.Shared, "checkpoint")
	key := paidKey{
		caseName: record.Envelope.Case, owner: record.Key.Owner, checkpoint: checkpoint,
		op: call.Op, service: call.Service, target: call.Target, audio: call.AudioS,
	}
	if len(call.Interval) == 2 {
		key.start, key.end = call.Interval[0], call.Interval[1]
	}
	return key
}

func comparePaid(python, goRecords []Record) []Diff {
	left, right := paidCounts(python), paidCounts(goRecords)
	diffs := []Diff{}
	for key, count := range left {
		if count > right[key] {
			diffs = append(diffs, paidDiff(key, "missing_in_go", count-right[key]))
		}
	}
	for key, count := range right {
		if count > left[key] {
			diffs = append(diffs, paidDiff(key, "missing_in_python", count-left[key]))
		}
	}
	slices.SortFunc(diffs, compareDiffOrder)
	return diffs
}

func paidDiff(key paidKey, kind string, count int) Diff {
	return Diff{Key: Key{Owner: key.owner}, Case: key.caseName, Path: "/paid", Kind: kind, Class: "S-paid", Count: count, Label: "go_gap"}
}

func compareDiffOrder(a, b Diff) int {
	if order := cmp.Compare(a.Case, b.Case); order != 0 {
		return order
	}
	if order := cmp.Compare(a.Key.Owner, b.Key.Owner); order != 0 {
		return order
	}
	if order := cmp.Compare(a.Kind, b.Kind); order != 0 {
		return order
	}
	return cmp.Compare(a.Count, b.Count)
}

// Live observations can legitimately omit the edit or speech evidence that
// requires projection. Keep that coverage separate from agreement.
func liveCoverage(left, right []Record) []Finding {
	a, b := streamCoverage(left), streamCoverage(right)
	findings := []Finding{}
	if a.present || b.present {
		if !a.edit || !b.edit {
			findings = append(findings, Finding{Path: "/edit", Label: "insufficient_evidence"})
		}
		if !a.speech || !b.speech {
			findings = append(findings, Finding{Path: "/shared/measured_s", Label: "insufficient_evidence"})
		}
	}
	return findings
}

type coverage struct{ present, edit, speech bool }

func streamCoverage(records []Record) coverage {
	var seen coverage
	for _, record := range records {
		if record.Envelope.Case == "live" {
			seen.present = true
			seen.edit = seen.edit || record.Edit != nil
			seen.speech = seen.speech || record.Edit != nil ||
				record.Shared["measured_s"] != nil || record.Shared["charged_s"] != nil
		}
	}
	return seen
}
