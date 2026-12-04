package batchledger

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type handBackPin struct {
	pin
	HeadDigest string `firestore:"handed_back_head_digest"`
}

// HandBack publishes a drained Go head and switches the pin to Python in the
// same transaction. The caller must close admission and drain the Go owner first.
func (l *Ledger) HandBack(ctx context.Context, a queue.Admitting, owner batch.Owner, head rules.Head) error {
	if owner.Epoch <= 0 || owner.Epoch == math.MaxInt64 || head.Sequence < 0 ||
		head.ProjectedSequence != head.Sequence || (head.Sequence > 0) != (head.Tail != "") ||
		(head.Sequence > 0) != (head.Watermark != nil) {
		return ErrInput
	}
	fields := pythonHead(owner, head)
	wire, err := json.Marshal(fields)
	if err != nil {
		return ErrInput
	}
	digest := sha256.Sum256(wire)
	headDigest := hex.EncodeToString(digest[:])
	ref, err := l.pinRef(owner.ID)
	if err != nil {
		return err
	}
	fields["handed_back_head_digest"] = headDigest
	fields["handed_back_at"] = l.clock.Now()
	return l.admissionTxn(ctx, a, owner.ID, func(t transaction) error {
		if epochErr := t.checkGlobalEpoch(); epochErr != nil {
			return epochErr
		}
		currentPrivacy, err := t.privacy(owner.ID)
		if err != nil {
			return err
		}
		if currentPrivacy.blocked || currentPrivacy.purging || currentPrivacy.memoBlocked {
			return ErrPrivacy
		}
		var row handBackPin
		if _, err := t.read(ref, &row); err != nil {
			return err
		}
		switch {
		case row.Engine == pythonEngine && row.Epoch == owner.Epoch+1 && row.HeadDigest == headDigest:
			return nil
		case row.Engine != goEngine || row.Epoch != owner.Epoch || row.Revision == math.MaxInt64:
			return ErrPin
		}
		fields["revision"] = row.Revision + 1
		t.counts.writes++
		return t.tx.Update(ref, fields)
	})
}

func pythonHead(owner batch.Owner, head rules.Head) map[string]any {
	fields := map[string]any{
		"batch_engine":         pythonEngine,
		"batch_engine_epoch":   owner.Epoch + 1,
		"log_sequence":         head.Sequence,
		"log_tail":             nil,
		"watermark":            nil,
		"projection_watermark": nil,
	}
	if head.Tail != "" {
		fields["log_tail"] = head.Tail
		fields["projection_watermark"] = head.Tail
	}
	if head.Watermark != nil {
		fields["watermark"] = map[string]any{
			"capture_at": head.Watermark.CaptureAt,
			"segment_id": head.Watermark.SegmentID,
		}
	}
	return fields
}
