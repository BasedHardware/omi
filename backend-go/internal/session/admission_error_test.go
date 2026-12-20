package session

import (
	"errors"
	"fmt"
	"testing"
)

func TestIngestAdmissionDetail(t *testing.T) {
	audio := []Audio{{Bytes: []byte{1}, Duration: 1, Route: GPU}}
	for _, tc := range []struct {
		detail  string
		input   []Audio
		details UploadDetails
	}{
		{"ingest_manifest", audio, UploadDetails{Kind: NativeRecord, ContentID: "id"}},
		{"prepare_envelope", nil, UploadDetails{}},
		{"prepare_audio", []Audio{{Route: GPU}}, UploadDetails{}},
		{"prepare_manifest_key", audio, UploadDetails{Keys: []IdempotencyKey{"missing"}}},
	} {
		_, err := (Intake{}).AdmitUpload(t.Context(), "owner", tc.input, tc.details)
		if !errors.Is(err, ErrInvalid) || AdmissionDetail(fmt.Errorf("private: %w", err)) != tc.detail {
			t.Errorf("got %v, detail %q, want ErrInvalid and %q", err, AdmissionDetail(err), tc.detail)
		}
	}
}
