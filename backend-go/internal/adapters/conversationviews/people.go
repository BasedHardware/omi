package conversationviews

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// PrepareSpeech reads a projected conversation in the caller's snapshot.
// Stats use the corrected labels. Teaching must also check the original label.
func (s *Store) PrepareSpeech(ctx context.Context, tx docstore.TenantReadTx, owner, id string, row map[string]any, remaining *int, correct bool) error {
	b := &readmodel.Budget{MaxDocuments: *remaining}
	var spent error
	t := storedcodec.Transcript(s.codec, owner, row, s.parts(ctx, tx, id, b, &spent))
	*remaining -= b.Charged
	if spent != nil {
		return context.DeadlineExceeded
	}
	if t.Outcome == "unavailable" || t.Outcome == "unprovable" {
		return storedcodec.ErrUndecodable
	}
	row["transcript_segments"] = t.Segments
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
	}
	if correct {
		return rowprep.PrepareSpeakers(row, t.PartEnds, owner, s.codec, s.list.clk.Now(), nil, reveal)
	}
	if raw := row["manual_speaker_assignments"]; raw != nil {
		receipt, err := reveal(raw, pyvalue.Truthy(row["manual_speaker_assignments_compressed"]))
		if err != nil {
			return err
		}
		row["manual_speaker_assignments"] = receipt
	}
	return nil
}

// PrepareTitles applies the rename before the history lock. The account and
// device check is shared by all old conversations in this response.
func PrepareTitles(tx docstore.TenantReadTx, rows map[string]map[string]any, now time.Time, payload, platform, version string) {
	rule := parseHistory(payload, platform, version)
	checked, hide := false, false
	for _, row := range rows {
		rowprep.ApplyUserTitle(row)
		if rule == nil || !historygate.Old(rule.Settings, row, now) {
			continue
		}
		if !checked {
			hide = hiddenHistory(tx, rule, row, now)
			checked = true
		}
		if hide {
			row["structured"] = nil
		}
	}
}
