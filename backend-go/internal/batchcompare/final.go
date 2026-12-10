package batchcompare

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"maps"
	"slices"
	"strings"
)

// FinalState is the quiet replay snapshot. Conversation document IDs are local;
// the capture identities establish which chunks each document contains.
type FinalState struct {
	Schema        string               `json:"schema"`
	PolicyDigest  string               `json:"policy_digest"`
	Case          string               `json:"case"`
	ImplSHA       string               `json:"impl_sha"`
	Uploads       []FinalUpload        `json:"uploads"`
	Conversations []FinalConversation  `json:"conversations"`
	Firestore     *FirestoreOperations `json:"firestore,omitempty"`
}

// FinalMetrics captures transcript text, speech duration, and paid calls for replay comparison.
type FinalMetrics struct {
	// Text contains ordered HMACs of the space-delimited text. This permits a
	// digest of concatenated transcripts without putting text on the wire.
	Text     []string         `json:"text"`
	SpeechMS int64            `json:"speech_ms"`
	Paid     map[string]int64 `json:"paid"`
}

// FinalUpload records the quiet outcome of one upload.
type FinalUpload struct {
	Owner string `json:"owner"`
	ID    string `json:"id"`
	FinalMetrics
}

// Capture identifies a source interval represented in a conversation.
type Capture struct {
	ID      string `json:"id"`
	StartUS int64  `json:"start_us"`
	EndUS   int64  `json:"end_us"`
}

// FinalConversation records a conversation's source intervals and quiet outcome.
type FinalConversation struct {
	Owner    string    `json:"owner"`
	Captures []Capture `json:"captures"`
	FinalMetrics
}

const (
	// GBSplit identifies the approved capture-gap grouping rule.
	GBSplit = "GB-SPLIT"
	// FinalSchema is the version of the final replay snapshot format.
	FinalSchema = "batch-final/v1"
)

// FinalText hashes rendered segment text with one space between adjacent
// segments. It preserves punctuation, case and spaces inside segments.
func FinalText(secret []byte, owner string, segments []string) []string {
	var tokens []string
	key := OwnerDigestKey(secret, owner)
	for _, segment := range segments {
		if segment == "" {
			continue
		}
		for word := range strings.SplitSeq(segment, " ") {
			mac := hmac.New(sha256.New, key)
			mac.Write([]byte("batch-final-text/v1\x00" + word)) // hash.Hash.Write never returns an error.
			tokens = append(tokens, hex.EncodeToString(mac.Sum(nil)))
		}
	}
	return tokens
}

func (m FinalMetrics) digest() [sha256.Size]byte {
	// Each token has the same fixed width, validated before comparison.
	return sha256.Sum256([]byte(strings.Join(m.Text, "")))
}

func (m FinalMetrics) valid() bool {
	if m.SpeechMS < 0 {
		return false
	}
	for route, count := range m.Paid {
		if route == "" || count <= 0 {
			return false
		}
	}
	for _, token := range m.Text {
		if _, err := hex.DecodeString(token); len(token) != 64 || err != nil || token != strings.ToLower(token) {
			return false
		}
	}
	return true
}

func (s FinalState) valid() bool {
	if s.Schema != FinalSchema || !validHex(s.PolicyDigest, 64) || s.Case == "" || s.Uploads == nil || s.Conversations == nil {
		return false
	}
	uploads := make(map[[2]string]bool)
	for _, u := range s.Uploads {
		key := [2]string{u.Owner, u.ID}
		if u.Owner == "" || u.ID == "" || uploads[key] || !u.valid() {
			return false
		}
		uploads[key] = true
	}
	captures := make(map[[2]string]bool)
	for _, c := range s.Conversations {
		if c.Owner == "" || len(c.Captures) == 0 || !c.valid() {
			return false
		}
		for _, capture := range c.Captures {
			key := [2]string{c.Owner, capture.ID}
			if capture.ID == "" || capture.EndUS <= capture.StartUS || captures[key] {
				return false
			}
			captures[key] = true
		}
	}
	return true
}

// CompareFinal compares quiet outcomes independently of intermediate edits.
func CompareFinal(python, goState FinalState) Report {
	return compareFinal(python, goState, false)
}

// CompareFinalWithFirestore qualifies quiet outcomes and requires paired cost evidence.
func CompareFinalWithFirestore(python, goState FinalState) Report {
	return compareFinal(python, goState, true)
}

func compareFinal(python, goState FinalState, requireBudget bool) Report {
	report := compareFinalOutcomes(python, goState)
	if report.InputError || (!requireBudget && python.Firestore == nil && goState.Firestore == nil) {
		return report
	}
	if !python.Firestore.complete() || !goState.Firestore.complete() {
		report.InputError = true
		return report
	}
	for _, operation := range firestoreOverages(python.Firestore, goState.Firestore) {
		report.finalDiff("firestore_budget", operation, "")
	}
	return report
}

func compareFinalOutcomes(python, goState FinalState) Report {
	report := Report{Diffs: []Diff{}, Findings: []Finding{}, Rules: []RuleCount{{ID: GBSplit, Status: "Approved"}}}
	if python.Case != goState.Case || python.PolicyDigest != goState.PolicyDigest || !python.valid() || !goState.valid() {
		report.InputError = true
		return report
	}
	owners := make(map[string]bool)
	uploads := make(map[[2]string][2]*FinalMetrics)
	for side, state := range []FinalState{python, goState} {
		for _, u := range state.Uploads {
			key := [2]string{u.Owner, u.ID}
			pair := uploads[key]
			pair[side] = &u.FinalMetrics
			uploads[key] = pair
		}
		for _, c := range state.Conversations {
			owners[c.Owner] = true
		}
	}
	strictUpload := make(map[string]bool)
	for _, key := range slices.SortedFunc(maps.Keys(uploads), compareFinalKeys) {
		pair := uploads[key]
		before := report.GateCount
		if pair[0] == nil || pair[1] == nil {
			report.finalDiff("upload", "coverage", "")
		} else {
			report.finalMetrics("upload", *pair[0], *pair[1])
		}
		if report.GateCount > before {
			strictUpload[key[0]] = true
		}
	}
	for _, owner := range slices.Sorted(maps.Keys(owners)) {
		left, leftErr := groupsOf(python, owner)
		right, rightErr := groupsOf(goState, owner)
		if leftErr != nil || rightErr != nil {
			report.InputError = true
			return report
		}
		report.compareGroups(left, right, strictUpload[owner])
	}
	return report
}

func compareFinalKeys(a, b [2]string) int {
	if order := strings.Compare(a[0], b[0]); order != 0 {
		return order
	}
	return strings.Compare(a[1], b[1])
}

func (r *Report) finalDiff(boundary, family, rule string) {
	d := Diff{Boundary: boundary, Path: "/" + family, Class: family, Kind: "changed", Label: "go_gap"}
	if rule != "" {
		d.RuleID, d.Label = rule, "by_design:"+rule
	} else {
		r.GateCount++
	}
	r.Diffs = append(r.Diffs, d)
}

func (r *Report) finalMetrics(boundary string, a, b FinalMetrics) {
	if a.digest() != b.digest() {
		r.finalDiff(boundary, "text", "")
	}
	if a.SpeechMS != b.SpeechMS {
		r.finalDiff(boundary, "speech", "")
	}
	if !maps.Equal(a.Paid, b.Paid) {
		r.finalDiff(boundary, "paid", "")
	}
}
