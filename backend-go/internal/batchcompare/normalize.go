package batchcompare

import (
	"cmp"
	"maps"
	"slices"
	"strconv"
	"time"
)

type tokenScope struct {
	caseName, owner, subject, kind string
}

type tokenIdentity struct {
	scope tokenScope
	raw   string
}

type tokenIssuer struct {
	ordinal map[tokenIdentity]string
	next    map[tokenScope]int
	owners  map[tokenIdentity]string
	bad     map[recordAddress]map[string]bool
}

// Normalize orders the stream and replaces issued token identities with scoped
// ordinals. It checks issue/use relationships in logical sequence order.
func Normalize(records []Record) ([]Record, []Finding) {
	ordered := slices.Clone(records)
	captures := captureTimes(ordered)
	slices.SortStableFunc(ordered, func(left, right Record) int {
		return canonicalOrder(left, right, captures)
	})
	issuer := tokenIssuer{
		ordinal: make(map[tokenIdentity]string), next: make(map[tokenScope]int),
		owners: make(map[tokenIdentity]string), bad: make(map[recordAddress]map[string]bool),
	}
	for _, record := range ordered {
		for _, kind := range slices.Sorted(maps.Keys(record.Issued)) {
			issuer.issue(record, kind, record.Issued[kind])
		}
		for _, call := range record.External {
			issuer.issue(record, "external", call.Identity)
		}
	}
	issuer.checkUses(ordered)
	findings := []Finding{}
	for i, original := range ordered {
		record, issues := issuer.normalizeRecord(original)
		ordered[i] = record
		findings = append(findings, issues...)
	}
	return ordered, findings
}

type captureKey struct {
	caseName, owner, unit string
}

func unitCaptureKey(record Record) captureKey {
	return captureKey{record.Envelope.Case, record.Key.Owner, record.Key.Subject.ID}
}

func captureTimes(records []Record) map[captureKey]time.Time {
	captures := make(map[captureKey]time.Time)
	for _, record := range records {
		if record.Key.Subject.Kind != "unit" {
			continue
		}
		stamp := instantValue(record.Instant, "capture_at")
		key := unitCaptureKey(record)
		if current := captures[key]; !stamp.IsZero() && (current.IsZero() || stamp.Before(current)) {
			captures[key] = stamp
		}
	}
	return captures
}

func canonicalOrder(left, right Record, captures map[captureKey]time.Time) int {
	if order := compareOwner(left, right); order != 0 {
		return order
	}
	if order := cmp.Compare(left.Key.Subject.Kind, right.Key.Subject.Kind); order != 0 {
		return order
	}
	if left.Key.Subject.Kind == "unit" {
		if order := captures[unitCaptureKey(left)].Compare(captures[unitCaptureKey(right)]); order != 0 {
			return order
		}
		if order := cmp.Compare(left.Key.Subject.ID, right.Key.Subject.ID); order != 0 {
			return order
		}
	}
	return sequenceOrder(left, right)
}

func compareOwner(left, right Record) int {
	if order := cmp.Compare(left.Envelope.Case, right.Envelope.Case); order != 0 {
		return order
	}
	return cmp.Compare(left.Key.Owner, right.Key.Owner)
}

func sequenceOrder(left, right Record) int {
	if order := cmp.Compare(left.Key.Seq, right.Key.Seq); order != 0 {
		return order
	}
	if order := cmp.Compare(boundaryRank(left.Key.Boundary), boundaryRank(right.Key.Boundary)); order != 0 {
		return order
	}
	return cmp.Compare(left.Key.Subject.ID, right.Key.Subject.ID)
}

func boundaryRank(boundary string) int {
	return slices.Index([]string{
		"intake", "admission", "allowance_hold", "allowance_release", "lease", "retry", "quarantine", "dead_letter",
		"recovery", "complete", "merge_commit", "projection_assign", "projection_part", "projection_hold",
		"followup_ready", "usage_commit", "upload_complete", "status_view", "privacy_refusal", "purge",
		"expire", "retention_delete", "record_seal", "wal_handoff",
	}, boundary)
}

func scopeFor(record Record, kind string) tokenScope {
	scope := tokenScope{record.Envelope.Case, record.Key.Owner, "", kind}
	switch kind {
	case "lease", "intent", "result", "outbox":
		scope.subject = record.Key.Subject.ID
	case "run_lease":
		scope.subject, _ = stringField(record.Shared, "partition")
	}
	return scope
}

func stringField(fields map[string]any, name string) (string, bool) {
	value, ok := fields[name].(string)
	return value, ok
}

func (issuer tokenIssuer) issue(record Record, kind string, value any) {
	key, ok := issuedIdentity(record, kind, value)
	if !ok || !canIssue(record, kind) {
		return
	}
	if key.scope.subject != "" {
		global := key
		global.scope.subject = ""
		if prev := issuer.owners[global]; prev != "" && prev != key.scope.subject {
			issuer.mark(record, kind)
		}
		issuer.owners[global] = key.scope.subject
	}
	if _, exists := issuer.ordinal[key]; !exists {
		issuer.next[key.scope]++
		issuer.ordinal[key] = kind + "#" + strconv.Itoa(issuer.next[key.scope])
	}
}

func issuedIdentity(record Record, kind string, value any) (tokenIdentity, bool) {
	raw, ok := tokenValue(value)
	if !ok {
		// Callers building typed in-process records typically use integers.
		switch number := value.(type) {
		case int:
			raw, ok = "n:"+strconv.Itoa(number), number >= 0
		case int64:
			raw, ok = "n:"+strconv.FormatInt(number, 10), number >= 0
		case uint64:
			raw, ok = "n:"+strconv.FormatUint(number, 10), true
		}
	}
	return tokenIdentity{scopeFor(record, kind), raw}, ok
}

func canIssue(record Record, kind string) bool {
	switch kind {
	case "job":
		return record.Key.Boundary == "intake" && record.Disposition == "accepted"
	case "lease":
		return record.Key.Boundary == "lease" && oneOf("leased claimed", record.Disposition)
	case "intent":
		return record.Key.Boundary == "recovery" && record.Disposition == "prepared"
	case "result":
		return record.Key.Boundary == "complete" && record.Disposition == "result_ready"
	case "outbox":
		return record.Key.Boundary == "projection_assign" && record.Disposition == "assigned"
	case "allowance":
		return record.Key.Boundary == "allowance_hold" && record.Disposition == "held_unfunded"
	case "run_lease":
		return record.Key.Boundary == "record_seal" && record.Disposition == "sealed"
	default:
		return kind == "external"
	}
}

func (issuer tokenIssuer) mark(record Record, kind string) {
	address := addressFor(record)
	if issuer.bad[address] == nil {
		issuer.bad[address] = make(map[string]bool)
	}
	issuer.bad[address][kind] = true
}

type tokenTimeline struct {
	issued map[tokenIdentity]bool
	latest map[tokenScope]string
	first  map[recordAddress]string
	expiry map[tokenScope]time.Time
}

func (issuer tokenIssuer) checkUses(ordered []Record) {
	logical := slices.Clone(ordered)
	slices.SortStableFunc(logical, func(left, right Record) int {
		if order := compareOwner(left, right); order != 0 {
			return order
		}
		return sequenceOrder(left, right)
	})
	timeline := tokenTimeline{
		issued: make(map[tokenIdentity]bool), latest: make(map[tokenScope]string),
		first: make(map[recordAddress]string), expiry: make(map[tokenScope]time.Time),
	}
	for _, record := range logical {
		for kind, token := range record.Issued {
			key, ok := issuedIdentity(record, kind, token)
			if !ok || !timeline.check(record, key, kind) {
				issuer.mark(record, kind)
			}
		}
	}
}

func (timeline tokenTimeline) check(record Record, key tokenIdentity, kind string) bool {
	if !timeline.checkJob(record, key, kind) {
		return false
	}
	if kind == "lease" && !timeline.checkLease(record, key) {
		return false
	}
	if canIssue(record, kind) {
		timeline.issued[key] = true
		timeline.latest[key.scope] = key.raw
		return true
	}
	if !timeline.issued[key] {
		return false
	}
	if kind == "lease" || kind == "intent" || kind == "result" {
		return timeline.checkCurrent(record, key)
	}
	return true
}

func (timeline tokenTimeline) checkLease(record Record, key tokenIdentity) bool {
	if canIssue(record, "lease") {
		issued := instantValue(record.Instant, "issued_at")
		priorExpiry := timeline.expiry[key.scope]
		if timeline.issued[key] || (!issued.IsZero() && issued.Before(priorExpiry)) {
			return false
		}
		timeline.expiry[key.scope] = instantValue(record.Instant, "expires_at")
		return true
	}
	if key.raw != timeline.latest[key.scope] || record.Disposition == "refused_stale" {
		return true
	}
	switch record.Key.Boundary {
	case "complete", "retry", "quarantine", "dead_letter":
		delete(timeline.expiry, key.scope)
	case "lease":
		if record.Disposition == "renewed" {
			timeline.expiry[key.scope] = instantValue(record.Instant, "expires_at")
		}
	}
	return true
}

func (timeline tokenTimeline) checkJob(record Record, key tokenIdentity, kind string) bool {
	if kind != "job" || record.Key.Subject.Kind != "upload" {
		return true
	}
	address := addressFor(record)
	address.key.Seq, address.key.Boundary = 0, ""
	first := timeline.first[address]
	if first == "" && canIssue(record, kind) {
		timeline.first[address] = key.raw
		return true
	}
	return first == key.raw
}

func (timeline tokenTimeline) checkCurrent(record Record, key tokenIdentity) bool {
	isCurrent := timeline.latest[key.scope] == key.raw
	if record.Disposition == "refused_stale" {
		// A current token may still be refused for an expired time or a
		// privacy/funding fence. A previously issued stale token may be logged.
		return true
	}
	return isCurrent
}

func (issuer tokenIssuer) normalizeRecord(record Record) (Record, []Finding) {
	findings := []Finding{}
	record.Issued = maps.Clone(record.Issued)
	for _, kind := range slices.Sorted(maps.Keys(record.Issued)) {
		key, _ := issuedIdentity(record, kind, record.Issued[kind])
		record.Issued[kind] = issuer.ordinal[key]
		if issuer.bad[addressFor(record)][kind] {
			findings = append(findings, finding(record, "/issued/"+kind, "invalid_token_binding"))
		}
	}
	scope := scopeFor(record, "job")
	if normalized := issuer.ordinal[tokenIdentity{scope, "s:" + record.Key.Subject.ID}]; normalized != "" && record.Key.Subject.Kind == "upload" {
		record.Key.Subject.ID = normalized
	}
	record.External = slices.Clone(record.External)
	for i := range record.External {
		key, _ := issuedIdentity(record, "external", record.External[i].Identity)
		record.External[i].Identity = issuer.ordinal[key]
	}
	return record, append(findings, checkClocks(record)...)
}

func checkClocks(record Record) []Finding {
	findings := []Finding{}
	if !clocksWithinWindow(record.Instant) {
		findings = append(findings, finding(record, "/instant", "invalid_clock"))
	}
	mode, _ := stringField(record.Evidence, "clock_mode")
	for _, expiry := range []struct{ end, duration string }{
		{"expires_at", "lease_s"}, {"due_at", "retry_delay_s"}, {"due_at", "due_delay_s"},
	} {
		if issue, exists := checkExpiry(record, mode, expiry.end, expiry.duration); exists {
			findings = append(findings, issue)
		}
	}
	return findings
}

func instantValue(bag map[string]string, key string) time.Time {
	value, err := time.Parse(time.RFC3339Nano, bag[key])
	if err != nil {
		return time.Time{}
	}
	return value
}

func clocksWithinWindow(instants map[string]string) bool {
	start, end := instantValue(instants, "started_at"), instantValue(instants, "finished_at")
	issued := instantValue(instants, "issued_at")
	if start.IsZero() && end.IsZero() {
		return true
	}
	return !start.IsZero() && !end.IsZero() && !end.Before(start) &&
		(issued.IsZero() || (!issued.Before(start) && !issued.After(end)))
}

func checkExpiry(record Record, mode, end, duration string) (Finding, bool) {
	if record.Duration[duration] == "" {
		return Finding{}, false
	}
	base, expiry := instantValue(record.Instant, "issued_at"), instantValue(record.Instant, end)
	if mode == "relational" || (base.IsZero() && expiry.IsZero()) {
		return finding(record, "/instant/"+end, "insufficient_evidence"), true
	}
	millis := secondMillis(record.Duration[duration])
	elapsed := expiry.Sub(base)
	if base.IsZero() || expiry.IsZero() || elapsed%time.Millisecond != 0 || millis != elapsed.Milliseconds() {
		return finding(record, "/instant/"+end, "invalid_clock"), true
	}
	return Finding{}, false
}

func finding(record Record, path, label string) Finding {
	return Finding{Side: record.Envelope.Side, Boundary: record.Key.Boundary, Path: path, Label: label}
}
