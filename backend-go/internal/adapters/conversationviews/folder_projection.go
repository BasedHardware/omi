package conversationviews

import (
	"context"
	"errors"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type folderPage struct {
	id    string
	shown map[string]bool
	views []folders.View
	// withdrawn names, by path, the cards of this window a withdrawn recording stands behind.
	withdrawn map[string]bool
	facts     readmodel.OwnerFacts
	history   *historyRule
	applies   *bool
}

func (p *folderPage) reset(s *Store, tx docstore.TenantReadTx, owner string, b *viewBudget) {
	p.views = []folders.View{}
	p.shown = map[string]bool{}
	p.applies = nil
	var zones *rowfacts.ZoneCache
	if s.list != nil {
		zones = s.list.cfg.Zones
	}
	p.facts = rowfacts.New(tx, owner, s.codec, b.clk, zones, &b.Budget)
	p.facts.SuggestableVoices = voicefacts.New(tx, owner, s.codec, b.clk, &b.Budget)
}

// Only ValidationError is caught by the folder router. Projection exceptions
// reach Starlette, while budget exhaustion and unproven Go values fail the page.
func folderProjectionError(err error) error {
	switch {
	case errors.Is(err, convwire.ErrInvalid):
		return nil
	case errors.Is(err, readmodel.ErrBudgetExhausted):
		return err
	case errors.Is(err, readmodel.ErrUnprovable), errors.Is(err, convwire.ErrUnproven):
		return folderFallback()
	}
	return &apix.Error{Status: 500, Reason: folders.ReasonViewsUnported, Raw: []byte("Internal Server Error"),
		Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func folderFallback() error {
	return &apix.Error{Status: 503, Reason: folders.ReasonViewsUnported, Detail: "Conversation list temporarily unavailable"}
}

func (p *folderPage) checkSources(cards *disclosure.Cards, rows []docstore.ScanRow) error {
	if p == nil {
		return nil
	}
	p.withdrawn = map[string]bool{}
	return withdrawnCards(cards, rows, p.withdrawn)
}

// withdrawnCards notes in out, by path, each card of a window that a withdrawn source stands behind.
func withdrawnCards(cards *disclosure.Cards, rows []docstore.ScanRow, out map[string]bool) error {
	fields := make([]readmodel.Row, len(rows))
	for i, row := range rows {
		if row.Fields["id"] == nil {
			row.Fields["id"] = path.Base(row.Path)
		}
		fields[i] = row.Fields
	}
	gone, err := cards.WithdrawnSources(fields)
	if err != nil {
		return err
	}
	for i, row := range rows {
		out[row.Path] = gone[i]
	}
	return nil
}

// expand substitutes copies at the recording's position before visibility and paging.
func (p *folderPage) expand(tx docstore.TenantReadTx, rows []docstore.ScanRow, b *viewBudget) ([]docstore.ScanRow, error) {
	if p == nil {
		return rows, nil
	}
	out := make([]docstore.ScanRow, 0, len(rows))
	for _, row := range rows {
		if row.Fields["recording"] != true {
			out = append(out, row)
			continue
		}
		ids, err := p.copyIDs(row.Fields)
		if err != nil {
			return nil, err
		}
		if len(ids) == 0 {
			continue
		}
		if err = b.charge(len(ids)); err != nil {
			return nil, err
		}
		copies, err := tx.GetMany("conversations", ids)
		if err != nil {
			return nil, err
		}
		out = p.appendCopies(out, ids, copies)
	}
	return out, nil
}

func (s *Store) projectFolder(ctx context.Context, tx docstore.TenantReadTx, owner string, candidate docstore.ScanRow, opts pageOptions) error {
	p, b := opts.folder, opts.budget
	id := path.Base(candidate.Path)
	fields := candidate.Fields
	if playback.Withdrawn(fields) {
		return nil // search_disclosure.cards drops the row after paging, so its place stays used
	}
	fields["id"] = id
	var spent error
	transcript := storedcodec.Transcript(s.codec, owner, fields, s.parts(ctx, tx, id, &b.Budget, &spent))
	if spent != nil {
		return spent
	}
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
	}
	stored := readmodel.Stored{ID: id, Fields: fields}
	row, ok, err := rowprep.PrepareFolder(stored, transcript, owner, s.codec, reveal, p.facts, opts.now)
	if err != nil {
		return folderProjectionError(err)
	}
	if !ok {
		return nil
	}
	if p.withdrawn[candidate.Path] && !disclosure.NeedsProjection(row) {
		row, err = sourcedView(opts.cards, row)
		if errors.Is(err, ErrMissing) {
			return nil
		}
	} else {
		row, err = mixedView(opts.cards, row)
	}
	if err != nil {
		return err
	}
	if err = homeproject.CardHold(row, opts.now, s.CardHome); err != nil {
		return folderProjectionError(err)
	}
	if p.history != nil && historygate.Old(p.history.Settings, row, opts.now) {
		if p.applies == nil {
			p.applies = new(hiddenHistory(tx, p.history, row, opts.now))
		}
		if *p.applies {
			row = withheld(row)
		}
	}
	served, err := homeproject.FolderRow(row, opts.now)
	if err != nil {
		return folderProjectionError(err)
	}
	raw, err := convwire.Encode(served, s.ObserveDamage)
	if err != nil {
		return folderProjectionError(err)
	}
	p.views = append(p.views, folders.View{Body: raw})
	return nil
}

// withheld mirrors history_gate.withheld. Only metadata on the allowlist survives.
func withheld(row readmodel.Row) readmodel.Row {
	out := readmodel.Row{}
	for _, key := range []string{
		"id", "created_at", "updated_at", "started_at", "finished_at", "arrival_at", "recorded_start", "recorded_end", "clock",
		"capture_timezone", "capture_time_trust", "sync_content_revision", "status", "discarded", "deleted", "sync_merged_into",
		"dream_duplicate_of", "source", "imported", "kind", "home_hidden", "home_hidden_reason", "home_step",
		"tile_state", "recording", "v3_derived", "visibility", "starred", "folder_id", "folder_name", "capture_group",
		"is_call", "client_device_id", "client_platform", "data_protection_level",
	} {
		if v, ok := row[key]; ok {
			out[key] = v
		}
	}
	note := map[string]any{"title": "", "overview": "", "action_items": []any{}, "events": []any{}}
	prior, ok := row["structured"].(map[string]any)
	if category := prior["category"]; ok && category != nil && category != "" {
		note["category"] = category
	}
	out["structured"] = note
	out["is_locked"], out["lock_reason"] = true, "history"
	for _, key := range []string{"transcript_segments", "apps_results", "plugins_results", "suggested_summarization_apps", "match_snippets"} {
		out[key] = []any{}
	}
	return out
}

func (p *folderPage) copyIDs(fields map[string]any) ([]string, error) {
	claims, ok := fields["claims"].([]any)
	if !ok && fields["claims"] != nil {
		return nil, folderFallback()
	}
	ids := []string{}
	for _, raw := range claims {
		claim, ok := raw.(map[string]any)
		if !ok {
			continue
		}
		if claim["conversation_id"] == nil || claim["conversation_id"] == "" {
			continue
		}
		id, ok := claim["conversation_id"].(string)
		if !ok || !docstore.StorableID(id) {
			return nil, folderFallback()
		}
		if !p.shown[id] {
			ids = append(ids, id)
			p.shown[id] = true
		}
	}
	return ids, nil
}

func (p *folderPage) appendCopies(out []docstore.ScanRow, ids []string, copies []docstore.Snapshot) []docstore.ScanRow {
	for i, doc := range copies {
		fields := doc.Fields
		if !doc.Exists || fields["folder_user_set"] == true || fields["folder_id"] == p.id {
			continue
		}
		if fields["folder_id"] == nil || fields["folder_id"] == "" {
			fields["folder_id"] = p.id
		}
		out = append(out, docstore.ScanRow{Path: ids[i], Fields: fields})
	}
	return out
}
