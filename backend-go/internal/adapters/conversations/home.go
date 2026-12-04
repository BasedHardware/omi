package conversations

import (
	"crypto/rand"
	"encoding/hex"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// StageSyncBind commits the owner binding with the existing Home invalidation.
func StageSyncBind(tx *docstore.Tx, ref finalization.Ref, path docstore.Ref, fields map[string]any, version time.Time) error {
	return updateWithHome(tx, Ref(ref), path, fields, false, version)
}

const homeControlID = "home_feed_control"

type homeWrite struct {
	ref    docstore.Ref
	fields map[string]any
}

func updateWithHome(tx *docstore.Tx, ref Ref, path docstore.Ref, fields map[string]any, rotatePrivacy bool, version time.Time) error {
	if rotatePrivacy {
		stageSummaryLedgerSource(tx, path, fields)
	}
	home, err := stageHome(ref, fields)
	if err != nil {
		return err
	}
	if err := tx.UpdateAtVersion(path, fields, version); err != nil {
		return err
	}
	for _, update := range home {
		if err := tx.Merge(update.ref, update.fields); err != nil {
			return err
		}
	}
	if rotatePrivacy {
		return rotateBatchPrivacyToken(tx, ref.Owner)
	}
	return nil
}

// Preserve the Firestore version of the source read before its first summary
// or discard receipt. The ledger observes the committed receipt separately.
func stageSummaryLedgerSource(tx *docstore.Tx, path docstore.Ref, fields map[string]any) {
	rich := fields["summary_completed_at"] != nil
	decision := field[map[string]any](fields, "relevance_decision")
	emptyDiscard := fields["summary_discard_receipted"] == true && field[string](decision, "reason") == "empty_transcript"
	if !rich && !emptyDiscard {
		return
	}
	if field[int64](fields, "go_sync_inline_fanout_epoch") <= 0 &&
		field[int64](fields, finalization.SyncMinimumRevisionField) <= 0 {
		return
	}
	// The Home write gets the field mask but no metadata from the preceding
	// binding read. Capture only the document version and its binding here.
	var source struct {
		Engine      string         `firestore:"finalization_engine"`
		JobID       string         `firestore:"finalization_job_id"`
		JobRevision int64          `firestore:"finalization_revision"`
		Sync        int64          `firestore:"sync_content_revision"`
		Custody     map[string]any `firestore:"go_finalization_custody"`
	}
	version, err := tx.GetVersion(path, &source)
	if err != nil || version.IsZero() || source.Engine != "go" || source.JobID == "" ||
		source.JobRevision <= 0 || source.Sync <= 0 {
		return
	}
	name := "go_summary_ledger_source"
	if source.Custody != nil {
		name = finalization.FoldedCustodyField + ".summary_ledger_source"
	}
	proof := map[string]any{
		"source_revision": version.UnixMicro(), "sync_content_revision": source.Sync,
		"job_id": source.JobID, "finalization_revision": source.JobRevision,
	}
	if rich {
		proof["notes_written_at"] = fields["notes_written_at"]
	}
	fields[name] = proof
}

// stageHome mirrors the Python commit hook for these conversation field updates.
// The caller commits masked receipt upserts with the source update.
func stageHome(ref Ref, fields map[string]any) ([]homeWrite, error) {
	var entropy [32]byte
	if _, err := rand.Read(entropy[:]); err != nil {
		return nil, err
	}
	fields["home_source_version"] = uuidHex(entropy[:16])
	var contentWritten, structuredWritten bool
	for path := range fields {
		root, _, _ := strings.Cut(path, ".")
		switch root {
		case "transcript_segments", "user_corrections":
			contentWritten = true
		case "structured":
			structuredWritten = true
		}
	}
	if contentWritten {
		fields["home_content_invalidated"] = !structuredWritten
	}
	control := map[string]any{"ready": false, "generation": uuidHex(entropy[16:])}
	if ref.ID == homeControlID {
		control["home_dirty"] = true
		w, err := homeReceipt(ref.Owner, homeControlID, control)
		return []homeWrite{w}, err
	}
	dirty, err := homeReceipt(ref.Owner, ref.ID, map[string]any{"home_dirty": true})
	if err != nil {
		return nil, err
	}
	state, err := homeReceipt(ref.Owner, homeControlID, control)
	if err != nil {
		return nil, err
	}
	return []homeWrite{dirty, state}, nil
}

func uuidHex(nonce []byte) string {
	nonce[6] = nonce[6]&0x0f | 0x40
	nonce[8] = nonce[8]&0x3f | 0x80
	return hex.EncodeToString(nonce)
}

func homeReceipt(owner, id string, fields map[string]any) (homeWrite, error) {
	ref, err := docstore.Doc("users", owner, "episode_links", id)
	if err != nil {
		return homeWrite{}, err
	}
	return homeWrite{ref: ref, fields: fields}, nil
}
