package session

import (
	"crypto/sha256"
	"testing"
)

func TestKeyScopesContentToOwnerAndCapture(t *testing.T) {
	h := sha256.Sum256([]byte("audio"))
	first := Key("owner", 1, h)
	if first != Key("owner", 1, h) || first == Key("other", 1, h) || first == Key("owner", 2, h) {
		t.Fatal("key did not bind owner, capture and content")
	}
}

func TestNativeRecordManifest(t *testing.T) {
	key := Key("owner", 1, sha256.Sum256([]byte("audio")))
	ranges := []RecordRange{{Start: 1, End: 2, Revision: 1}}
	finish := &Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: 2}
	d := UploadDetails{Files: 1, Lane: "fresh", Keys: []IdempotencyKey{key}, Kind: NativeRecord, RecordRanges: ranges, Finish: finish}
	if !d.ValidManifest() {
		t.Fatal("single-request recording with chunk keys refused")
	}
	d.ContentID = string(key)
	for _, kind := range []Kind{NativeRecord, WAL, ExternalUpload} {
		d.Kind = kind
		if d.ValidManifest() {
			t.Fatalf("multipart %s accepted record evidence", kind)
		}
	}
	d.RecordRanges, d.Finish = nil, nil
	d.Kind = NativeRecord
	if d.ValidManifest() {
		t.Fatal("multipart native record accepted")
	}
	d.Kind = ExternalUpload
	if !d.ValidManifest() {
		t.Fatal("clean multipart external upload refused")
	}
}
