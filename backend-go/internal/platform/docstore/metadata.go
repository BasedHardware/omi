package docstore

import (
	"crypto/sha256"
	"errors"

	"strings"
	"time"

	"cloud.google.com/go/firestore"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// DocumentSizeError reports a Firestore document size rejection. The named
// document is kept as a private digest for comparison with a known reference.
type DocumentSizeError struct{ digest [32]byte }

func (*DocumentSizeError) Error() string { return "docstore: document size limit" }

// Named reports whether the rejection identified a document.
func (e *DocumentSizeError) Named() bool { return e.digest != [32]byte{} }

// Names compares the document with an in-process reference without exposing it.
func (e *DocumentSizeError) Names(ref Ref) bool { return e.digest == sha256.Sum256([]byte(ref.path)) }

// ErrFieldSize marks a rejected write with one field value over Firestore's
// 1,048,487-byte limit. The error is still a KindRejected CallError.
var ErrFieldSize = errors.New("docstore: field value size limit")

func fieldSizeRejection(message string) bool {
	return strings.Contains(message, "is longer than 1048487 bytes")
}

func sizeRejection(message string) *DocumentSizeError {
	// The emulator words the same limit as "maximum entity size is 1048576 bytes".
	if m := strings.ToLower(message); !strings.Contains(m, "exceeds the maximum allowed size") && !strings.Contains(m, "maximum entity size is") {
		return nil
	}
	result := &DocumentSizeError{}
	_, suffix, ok := strings.Cut(message, "/documents/")
	if ok {
		path, _, _ := strings.Cut(suffix, "'")
		parts := strings.Split(path, "/")
		if len(parts) >= 2 && len(parts)%2 == 0 {
			if ref, err := Doc(parts[0], parts[1], parts[2:]...); err == nil {
				result.digest = sha256.Sum256([]byte(ref.path))
			}
		}
	}
	return result
}

// GetVersion reads the document and its server-owned last-write timestamp.
// A zero timestamp means there was no document.
func (t *Tx) GetVersion(ref Ref, dst any) (time.Time, error) {
	_, updated, err := t.GetTimestamps(ref, dst)
	return updated, err
}

// GetTimestamps reads both server timestamps in the same snapshot as the
// fields. A subsequent edit changes the update time even for title-only edits.
func (t *Tx) GetTimestamps(ref Ref, dst any) (created, updated time.Time, err error) {
	snapshots, err := t.tx.GetAll([]*firestore.DocumentRef{t.store.client.Doc(ref.path)})
	if status.Code(err) == codes.NotFound {
		// A failed RPC says nothing about whether this document exists.
		return time.Time{}, time.Time{}, classifyMarkerRead(err)
	}
	if err != nil {
		return time.Time{}, time.Time{}, err
	}
	if len(snapshots) != 1 || snapshots[0] == nil {
		return time.Time{}, time.Time{}, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	snapshot := snapshots[0]
	if !snapshot.Exists() {
		return time.Time{}, time.Time{}, nil
	}
	if err := snapshot.DataTo(dst); err != nil {
		return time.Time{}, time.Time{}, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return snapshot.CreateTime, snapshot.UpdateTime, nil
}

// HasChildren reads at most one child from the named collection in this transaction.
func (t *Tx) HasChildren(parent Ref, collection string) (bool, error) {
	return t.HasChildMatching(parent, collection)
}

// Delete removes a document as part of the current fenced transaction.
func (t *Tx) Delete(ref Ref) error {
	return t.DeleteAtVersion(ref, time.Time{})
}

// DeleteAtVersion requires the document to have the observed server version.
// A zero version keeps Delete's unconditional behavior.
func (t *Tx) DeleteAtVersion(ref Ref, version time.Time) error {
	if err := t.notePrivacyWrite(ref, true, false, nil); err != nil {
		return err
	}
	if version.IsZero() {
		return t.tx.Delete(t.store.client.Doc(ref.path))
	}
	return t.tx.Delete(t.store.client.Doc(ref.path), firestore.LastUpdateTime(version))
}
