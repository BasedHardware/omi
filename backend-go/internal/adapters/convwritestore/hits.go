package convwritestore

import (
	"encoding/json"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (f selection) candidates(ids []string) []string {
	limit := f.PerPage
	if f.Page == 1 && f.Query != "" {
		limit = min(limit*2, 250)
	}
	seen := map[string]bool{}
	var page []string
	for _, id := range ids {
		if f.Page > 1 || !seen[id] {
			page = append(page, id)
		}
		seen[id] = true
		if len(page) == limit {
			break
		}
	}
	return page
}

func (s *Store) hits(tx docstore.TenantReadTx, uid string, f selection, ids []string, p *convwrite.Page) error {
	page := f.candidates(ids)
	snaps, err := tx.GetMany("conversations", page)
	if err != nil {
		return err
	}
	byID := map[string]map[string]any{}
	var visible []string
	for i, snap := range snaps {
		if !snap.Exists {
			continue
		}
		row, e := s.SearchRow(tx, uid, docstore.ScanRow{Path: page[i], Fields: snap.Fields}, f.Discarded)
		if e != nil {
			return e
		}
		if len(row) > 0 && !truthy(row["is_locked"]) {
			byID[page[i]] = row
			visible = append(visible, page[i])
		}
	}
	deleted, err := tx.DeletedConversations(visible)
	if err != nil {
		return convwrite.ErrMarkers
	}
	for id, gone := range deleted {
		if gone {
			delete(byID, id)
		}
	}
	return s.results(f, ids, page, byID, p)
}

func (s *Store) results(f selection, ids, page []string, rows map[string]map[string]any, p *convwrite.Page) error {
	phrase := f.Query
	if f.exact != "" {
		if f.Page > 1 {
			return nil
		}
		phrase = ""
	}
	for _, id := range page {
		row := rows[id]
		if row == nil || !speakerMatches(row, f.Speaker) || !f.inRange(row["created_at"]) {
			continue
		}
		if err := s.appendHit(row, phrase, p); err != nil {
			return err
		}
	}
	unlocked := 0
	for _, id := range ids {
		if rows[id] != nil {
			unlocked++
		}
	}
	if f.exact == "" && max(unlocked, len(p.Items)) >= f.PerPage {
		p.Total++
	}
	return nil
}

func (f selection) inRange(v any) bool {
	if f.Start == "" && f.End == "" {
		return true
	}
	var t time.Time
	switch x := v.(type) {
	case time.Time:
		t = x
	case int64:
		t = time.Unix(x, 0)
	case float64:
		t = time.UnixMicro(int64(x * 1e6))
	case string:
		dt, ok := rules.ParseISO(x)
		if !ok {
			return false
		}
		t = dt.Instant()
	default:
		return false
	}
	return (f.Start == "" || !t.Before(f.start)) && (f.End == "" || !t.After(f.end))
}

func speakerMatches(row map[string]any, id string) bool {
	if id == "" {
		return true
	}
	turns, _ := asList(row["transcript_segments"])
	for _, seg := range turns {
		t, _ := asMap(seg)
		if id == "user" && truthy(t["is_user"]) || id != "user" && t["person_id"] == id {
			return true
		}
	}
	return false
}

func (s *Store) appendHit(row map[string]any, phrase string, p *convwrite.Page) error {
	redactHit(row)
	body, err := s.SearchBody(row)
	if err != nil {
		return err
	}
	snippets := []map[string]any{}
	if phrase != "" {
		var card transcript
		if err = json.Unmarshal(body, &card); err != nil {
			return err
		}
		snippets = card.snippets(phrase)
	}
	extra, err := json.Marshal(snippets)
	if err != nil {
		return err
	}
	body = append(body[:len(body)-1], `,"match_snippets":`...)
	body = append(body, extra...)
	p.Items = append(p.Items, append(body, '}'))
	return nil
}

func redactHit(row map[string]any) {
	for _, key := range []string{"live_summary", "v3_live_summary", "speaker_match_scores", "owner_recognition_diagnostics", "owner_identity_observation_sha256"} {
		delete(row, key)
	}
	resolution, _ := asMap(row["speaker_resolution"])
	delete(resolution, "input_membership_sha256")
	delete(resolution, "owner_profile_compared")
	turns, _ := asList(row["transcript_segments"])
	for _, v := range turns {
		t, _ := asMap(v)
		for _, key := range []string{"speaker_match_scores", "speaker_word_seconds", "provider_speaker", "speaker_grouping_shadow", "speaker_grouping_shadow_expires_at", "speaker_grouping_internal"} {
			delete(t, key)
		}
	}
	structured, _ := asMap(row["structured"])
	delete(structured, "note_claims")
	if row["v3_derived"] != true || row["status"] != "in_progress" || !truthy(row["summary_covers_through"]) || row["v3_notes_written"] == true || truthy(row["notes_written_at"]) {
		return
	}
	sections, _ := asList(structured["sections"])
	for _, v := range sections {
		section, _ := asMap(v)
		if truthy(section["body_markdown"]) {
			delete(structured, "sections")
			break
		}
	}
}

func (f selection) scan() docstore.GroupScan {
	q := docstore.GroupScan{Collection: "conversations", FullDocument: true, DocumentIDDescending: true, Limit: 50, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}}
	if !f.Discarded {
		q.Filters = append(q.Filters, docstore.Filter{Field: "discarded", Operator: "==", Value: false})
	}
	if f.Start != "" {
		q.Filters = append(q.Filters, docstore.Filter{Field: "created_at", Operator: ">=", Value: f.start})
	}
	if f.End != "" {
		q.Filters = append(q.Filters, docstore.Filter{Field: "created_at", Operator: "<=", Value: f.end})
	}
	return q
}

func asList(raw any) ([]any, bool) { v, ok := raw.([]any); return v, ok }

type speakerPage struct {
	ids                               []string
	rows                              map[string]map[string]any
	scanned, visible, matched, offset int
}

func (s *Store) flushSpeaker(tx docstore.TenantReadTx, b *speakerPage, p *convwrite.Page) error {
	removed, err := tx.DeletedConversations(b.ids)
	if err != nil {
		return convwrite.ErrMarkers
	}
	b.scanned += len(b.ids)
	for _, id := range b.ids {
		if removed[id] || truthy(b.rows[id]["is_locked"]) {
			continue
		}
		if b.matched >= b.offset+p.PerPage {
			p.Total++
			break
		}
		if b.matched >= b.offset {
			if err = s.appendHit(b.rows[id], "", p); err != nil {
				return err
			}
		}
		b.matched++
	}
	clear(b.rows)
	b.ids = b.ids[:0]
	return nil
}

func (s *Store) browse(tx docstore.TenantReadTx, uid string, f selection, p *convwrite.Page) error {
	b := speakerPage{rows: map[string]map[string]any{}, offset: (min(f.Page, 1001) - 1) * f.PerPage}
	q := f.scan()
	for b.visible < 1000 && b.scanned < 2000 && p.Total == f.Page {
		q.Limit = min(50, 1000-b.visible, 2000-b.scanned-len(b.ids))
		if q.Limit <= 0 {
			break
		}
		page, err := tx.ScanChildren(nil, q)
		if err != nil {
			return err
		}
		if err = s.speakerBatch(tx, uid, f, p, &b, page); err != nil {
			return err
		}
		if len(page) < q.Limit {
			break
		}
		last := page[len(page)-1]
		q.AfterPath = last.Path
		q.After = []any{last.Fields["created_at"]}
	}
	if len(b.ids) > 0 {
		if err := s.flushSpeaker(tx, &b, p); err != nil {
			return err
		}
	}
	if b.scanned >= 2000 && p.Total == f.Page {
		p.Partial = true
		if len(p.Items) > 0 {
			p.Total++
		}
	}
	return nil
}

func (s *Store) speakerBatch(tx docstore.TenantReadTx, uid string, f selection, p *convwrite.Page, b *speakerPage, page []docstore.ScanRow) error {
	for _, snap := range page {
		b.scanned++
		row, err := s.SearchRow(tx, uid, snap, f.Discarded)
		if err != nil {
			return err
		}
		if len(row) == 0 {
			continue
		}
		b.visible++
		if speakerMatches(row, f.Speaker) {
			id := path.Base(snap.Path)
			b.ids = append(b.ids, id)
			b.rows[id] = row
		}
		if b.visible%100 == 0 || b.scanned+len(b.ids) >= 2000 {
			if err = s.flushSpeaker(tx, b, p); err != nil || p.Total > f.Page || b.scanned >= 2000 {
				return err
			}
		}
	}
	return nil
}
