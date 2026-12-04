package rules

import (
	"bytes"
	"math"
	"strings"
	"testing"
	"time"
)

func testAdmissionUpload() Upload {
	ref := ObjectRef{URI: "gs://stage/object", Generation: 39}
	unit := Unit{
		Key: UnitKey{SegmentID: "one"}, Audio: ref, DurationSeconds: 7200,
		Position: Position{CaptureAt: 1700000000.0000002}, CustodyDeadline: time.Unix(1800000000, 0),
		Route: Parakeet, Funding: Platform,
	}
	second := unit
	second.Key.SegmentID, second.Ordinal = "two", 1
	return Upload{
		OwnerID: "owner", Epoch: 3, UploadID: "proposed", ContentID: "content",
		Lane: BackfillLane, TotalFiles: 1, Archive: []ObjectRef{ref}, Units: []Unit{unit, second},
	}
}

// Cases follow the R7 B04 boundary and untrusted-target corpus scenarios.
func TestB04AdmissionEnvelopeBounds(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name string
		edit func(*Upload)
		want bool
	}{
		{"legacy defaults and exact 7200 seconds", func(*Upload) {}, true},
		{"missing last artifact", func(u *Upload) { u.Units[1].Audio.Generation = 0 }, false},
		{"zero duration", func(u *Upload) { u.Units[0].DurationSeconds = 0 }, false},
		{"one sample over cap", func(u *Upload) { u.Units[0].DurationSeconds += 1.0 / 16000 }, false},
		{"NaN duration", func(u *Upload) { u.Units[0].DurationSeconds = math.NaN() }, false},
		{"infinite capture", func(u *Upload) { u.Units[0].Position.CaptureAt = math.Inf(1) }, false},
		{"negative generation", func(u *Upload) { u.PrivacyGeneration = -1 }, false},
		{"mismatched generation", func(u *Upload) { u.Units[1].PrivacyGeneration = 1 }, false},
		{"128-character Unicode segment", func(u *Upload) { u.Units[0].Key.SegmentID = strings.Repeat("界", 128) }, true},
		{"129-character Unicode segment", func(u *Upload) { u.Units[0].Key.SegmentID = strings.Repeat("界", 129) }, false},
		{"invalid segment", func(u *Upload) { u.Units[0].Key.SegmentID = "x/y" }, false},
		{"invalid kind", func(u *Upload) { u.Units[0].Kind = "unknown" }, false},
		{"swapped siblings", func(u *Upload) { u.Units[0], u.Units[1] = u.Units[1], u.Units[0] }, false},
		{"duplicate segment", func(u *Upload) { u.Units[1].Key.SegmentID = u.Units[0].Key.SegmentID }, false},
		{"capture source is privacy only", func(u *Upload) {
			u.Units[1].Kind = CaptureSpan
			u.Units[1].CaptureSourceID = "source"
			u.Units[1].UntrustedCapture = true
		}, true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			u := testAdmissionUpload()
			tt.edit(&u)
			got, ok := NormalizeAdmission(u)
			if ok != tt.want {
				t.Fatalf("valid = %v, want %v", ok, tt.want)
			}
			if ok && (got.Units[1].TargetConversationID != "" || got.Units[0].Position.CaptureAt != u.Units[0].Position.CaptureAt) {
				t.Fatal("normalization changed assignment or capture precision")
			}
		})
	}
}

func TestB03AdmissionIdentityAndB08Funding(t *testing.T) {
	t.Parallel()
	receipt := ResultReceipt{Operation: "paid", Object: ObjectRef{URI: "gs://result/object", Generation: 2}, Outcome: Success}
	tests := []struct {
		name        string
		edit        func(*AdmissionInput)
		disposition AdmissionDisposition
		state       UnitState
	}{
		{"funded legacy generation", func(*AdmissionInput) {}, Accepted, Pending},
		{"unversioned exhausted", func(in *AdmissionInput) { in.Exhausted = true }, Retry503, ""},
		{"versioned exhaustion holds GPU and provider siblings", func(in *AdmissionInput) {
			in.Exhausted, in.EntitlementGeneration = true, 3
			in.Upload.Units[1].Route, in.Upload.Units[1].Recognizer = Provider, "soniox"
		}, Accepted, Held},
		{"BYOK stays on Python", func(in *AdmissionInput) { in.OwnKey = true }, Retry503, ""},
		{"unproven paid exemption", func(in *AdmissionInput) { in.Upload.Units[0].Funding = AlreadyPaid }, Retry503, ""},
		{"verified exemption", func(in *AdmissionInput) {
			in.Upload.Units = in.Upload.Units[:1]
			in.Exhausted = true
			in.AlreadyPaid = map[string]ResultReceipt{"one": receipt}
		}, Accepted, ResultReady},
		{"same input retains first handle", func(in *AdmissionInput) {
			in.Existing = &AdmissionDecision{Disposition: Accepted, UploadID: "first", Digest: "digest"}
		}, CacheHit, ""},
		{"changed input is busy", func(in *AdmissionInput) {
			in.Existing = &AdmissionDecision{Disposition: Accepted, UploadID: "first", Digest: "different"}
		}, Busy, ""},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			in := AdmissionInput{Upload: testAdmissionUpload()}
			tt.edit(&in)
			got := DecideAdmission(in, "digest")
			if got.Disposition != tt.disposition || (in.Existing != nil && got.UploadID != "first") {
				t.Fatalf("admission = %+v", got)
			}
			if tt.state != "" {
				if len(got.Units) != len(in.Upload.Units) {
					t.Fatalf("got %d siblings, want %d", len(got.Units), len(in.Upload.Units))
				}
				for _, unit := range got.Units {
					if unit.State != tt.state {
						t.Fatalf("state = %s, want %s", unit.State, tt.state)
					}
				}
			}
		})
	}
}

func TestB03CanonicalEnvelopeExcludesHandleAndPreservesFacts(t *testing.T) {
	t.Parallel()
	a := testAdmissionUpload()
	a.Binding.Source = "capture\u2028<>&"
	b := testAdmissionUpload()
	b.Binding.Source = a.Binding.Source
	b.UploadID = "another"
	b.Binding.DataProtectionLevel = "standard"
	before := canonicalForTest(t, a)
	if after := canonicalForTest(t, b); !bytes.Equal(before, after) || !bytes.Contains(after, []byte(b.Binding.Source)) {
		t.Fatalf("canonical retry differs: %s", after)
	}
	b.Units[0].Audio.Generation++
	if bytes.Equal(before, canonicalForTest(t, b)) {
		t.Fatal("object generation did not affect the digest input")
	}
	b.Units[0].Audio.Generation--
	b.Units[0].Position.CaptureAt = math.Nextafter(b.Units[0].Position.CaptureAt, math.Inf(1))
	if bytes.Equal(before, canonicalForTest(t, b)) {
		t.Fatal("adjacent binary64 capture values became identical")
	}
}

func canonicalForTest(t *testing.T, u Upload) []byte {
	t.Helper()
	u, ok := NormalizeAdmission(u)
	if !ok {
		t.Fatal("invalid fixture")
	}
	result, err := CanonicalAdmission(u)
	if err != nil {
		t.Fatal(err)
	}
	return result
}
