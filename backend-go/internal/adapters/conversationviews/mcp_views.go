package conversationviews

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const mcpDetailMask = mcpCardMask + " v3_recording_ids v3_derived v3_audio_erased v3_audio_purge_pending capture_time_trust manual_end early_recording_opened client_device_id device_key capture_device_key structured.sections transcript_segments transcript_segments_compressed manual_speaker_assignments manual_speaker_assignments_compressed has_transcript_corrections transcript_correction_overlay processing_deferred"

// All detail-bearing views use the same owner snapshot, visibility and
// transcript preparation. The caller checks the tombstone before entry.
func (s *Store) prepareMCPDetail(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, r docstore.ScanRow, budget *viewBudget) (storedDetail, mcpDoc, error) {
	row, err := storedProjection(r.Fields)
	if err != nil {
		return storedDetail{}, nil, err
	}
	if row.ID != "" && row.ID != q.ID || !mcpVisibleRow(row, q.Now) || playback.Quarantined(r.Fields) {
		return storedDetail{}, nil, ErrMissing
	}
	if row.Locked {
		return storedDetail{}, nil, ErrLocked
	}
	if !mcpProtection(row.Protection) {
		return storedDetail{}, nil, mcpoauth.ReadError(503, "This transcript is unavailable.")
	}
	if err = s.prepareMCPSpeech(tx, uid, q.ID, &row, r, budget); err != nil {
		return storedDetail{}, nil, err
	}
	return s.projectMCPSpeech(tx, uid, q, r, budget, row)
}

func (s *Store) prepareMCPSpeech(tx docstore.TenantReadTx, uid, id string, row *storedDetail, r docstore.ScanRow, budget *viewBudget) error {
	manifest, multipart := row.Transcript.(mcpDoc)
	compressed := row.Compressed
	if err := s.hydrateDetailMultipart(tx, uid, id, row, false, budget); err != nil {
		return err
	}
	corrected := r.Fields["has_transcript_corrections"] == true
	if !corrected && !multipart {
		return nil
	}
	segments, err := s.mcpSegments(uid, *row)
	if err != nil {
		return err
	}
	data := make([]any, len(segments))
	for i, seg := range segments {
		data[i] = seg
	}
	var overlay any
	if corrected {
		overlay = r.Fields["transcript_correction_overlay"]
		if multipart && overlay == nil {
			overlay, err = readCorrection(tx, id, budget)
			if err != nil {
				return err
			}
		}
		facts := rowfacts.New(tx, uid, s.codec, budget.clk, nil, &budget.Budget)
		entries, e := facts.Overlay(id, overlay)
		if e != nil {
			return correctionReadError(e)
		}
		data, err = rowprep.CorrectSegments(data, entries)
		if err != nil {
			return err
		}
	}
	// Python binds multipart pages to the manifest and its correction document.
	// Inline pages use v1. Keep an additive digest on Go-issued corrected pages
	// so a continuation returning to this runtime also checks the prepared text.
	if multipart {
		row.mcpRevision, err = multipartCursorRevision(manifest, row.Protection == "enhanced", compressed, overlay)
	} else {
		var b []byte
		b, err = json.Marshal(data)
		row.mcpCorrection = fmt.Sprintf("%x", sha256.Sum256(b))
	}
	if err != nil {
		return err
	}
	row.Transcript = openedEnhancedParts(data)
	return nil
}

func correctionReadError(err error) error {
	if errors.Is(err, readmodel.ErrBudgetExhausted) {
		return err
	}
	return mcpoauth.ReadError(503, "Transcript corrections unavailable.")
}

func mcpSize(v any) int {
	raw, err := json.Marshal(v)
	if err != nil {
		return 120001
	}
	return len(raw) + strings.Count(string(raw), "\"") + strings.Count(string(raw), "\\")
}

func (s *Store) mcpCards(tx docstore.TenantReadTx, uid string, rows []docstore.ScanRow, q mcpoauth.ReadQuery, budget *viewBudget) ([]mcpDoc, error) {
	out := make([]mcpDoc, 0, len(rows))
	remaining := 55000
	for _, r := range rows {
		card, err := mcpCard(r, q.Zone)
		if err != nil {
			return nil, err
		}
		card, err = selectMCPFields(card, q.Fields)
		if err != nil {
			return nil, err
		}
		if q.IncludeTranscript {
			if err = s.listSpeech(tx, uid, q, r, card, budget); err != nil {
				return nil, err
			}
		}
		remaining -= mcpSize(card) + 2
		if remaining < 0 {
			if len(out) == 0 {
				return nil, mcpoauth.ReadError(400, "Request fewer card fields.")
			}
			break
		}
		out = append(out, card)
	}
	return out, nil
}

func (s *Store) listSpeech(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, r docstore.ScanRow, card mcpDoc, budget *viewBudget) error {
	selectedFields := q.Fields
	q.Cursor, q.Offset, q.ID = "", 0, mcpValue[string](card["id"])
	q.Fields, q.FieldSelection, q.Participants, q.Summary = nil, nil, true, false
	if !q.ExplicitFormat {
		q.Format = "lines"
	}
	var data mcpDoc
	found, err := tx.Get([]string{"conversations", q.ID}, &data)
	if err != nil {
		return err
	}
	if !found {
		return ErrMissing
	}
	r.Fields = data
	row, projected, err := s.prepareMCPDetail(tx, uid, q, r, budget)
	if errors.Is(err, ErrLocked) {
		card["transcript_error"] = mcpDoc{"code": "paid_plan_required", "message": "A paid plan is required to access this conversation."}
		return nil
	}
	if err != nil {
		return err
	}
	selected, err := selectMCPFields(projected, selectedFields)
	if err != nil {
		return err
	}
	clear(card)
	maps.Copy(card, selected)
	page, err := s.mcpTranscript(uid, row, mcpDoc{}, q)
	if err != nil {
		return err
	}
	for _, key := range []string{"transcript", "transcript_segments", "transcript_range"} {
		if v, ok := mcpValue[mcpDoc](page["conversation"])[key]; ok {
			card[key] = v
		}
	}
	card["total_segments"], card["transcript_truncated"], card["transcript_next_cursor"] = page["total_segments"], page["truncated"], page["next_cursor"]
	return nil
}

func mcpOutline(row storedDetail, card mcpDoc, segments []mcpDoc, fields []string) (mcpDoc, error) {
	selected, err := selectMCPFields(card, fields)
	if err != nil {
		return nil, err
	}
	byID := map[string]int{}
	for i, seg := range segments {
		if seg["id"] != nil {
			byID[fmt.Sprint(seg["id"])] = i
		}
	}
	sections := []mcpDoc{}
	if row.Structured != nil {
		for i, raw := range row.Structured.Sections {
			if section, ok := raw.(mcpDoc); ok {
				sections = append(sections, outlineSection(i, section, byID, segments))
				if len(sections) > 100 {
					break
				}
			}
		}
	}
	return mcpDoc{"conversation": selected, "sections": sections[:min(len(sections), 100)], "sections_truncated": len(sections) > 100, "total_segments": len(segments), "truncated": false, "next_cursor": nil}, nil
}

func outlineSection(i int, section mcpDoc, index map[string]int, segs []mcpDoc) mcpDoc {
	heading := []rune(mcpValue[string](section["heading"]))
	item := mcpDoc{"index": i, "heading": string(heading[:min(len(heading), 200)]), "kind": nil, "first_segment": nil, "segment_count": nil, "start": nil, "end": nil}
	if k, ok := section["kind"].(string); ok {
		item["kind"] = k
	}
	first, last := len(segs), -1
	for _, ref := range mcpValue[[]any](section["source_segment_ids"]) {
		n, ok := index[fmt.Sprint(ref)]
		if !ok {
			continue
		}
		first, last = min(first, n), max(last, n)
		for _, key := range []string{"start", "end"} {
			t, valid := mcpSeconds(segs[n][key])
			current, present := mcpSeconds(item[key])
			if valid && (!present || key == "start" && t < current || key == "end" && t > current) {
				item[key] = max(0, t)
			}
		}
	}
	if last >= 0 {
		item["first_segment"], item["segment_count"] = first, last-first+1
	}
	return item
}

// MCPBatch resolves and projects each requested id once in a shared snapshot.
func (s *Store) MCPBatch(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (map[string]any, error) {
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	uid := c.Tenant()
	filters := mcpDoc{"ids": q.IDs, "max_segments": q.MaxSegments, "max_chars": q.MaxChars, "fields": q.FieldSelection, "summary_only": q.Summary, "include_participants": q.Participants}
	if q.ExplicitFormat && q.Format != "segments" {
		filters["format"] = q.Format
	}
	offset, err := mcpoauth.Offset(q, uid, "get_conversations_by_ids", filters)
	if err != nil || offset > len(q.IDs) {
		return nil, mcpoauth.ReadError(400, "Invalid cursor")
	}
	var out mcpDoc
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, e := mcpByIDs(tx, uid, q.IDs)
		if e != nil {
			return e
		}
		out, e = s.batchDetails(tx, uid, q, offset, filters, rows, budget)
		return e
	})
	return out, err
}

func mcpByIDs(tx docstore.TenantReadTx, uid string, ids []string) (map[string]docstore.ScanRow, error) {
	docs, err := tx.GetMany("conversations", ids)
	if err != nil {
		return nil, err
	}
	markers, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return nil, err
	}
	rows := map[string]docstore.ScanRow{}
	for i, d := range docs {
		if d.Exists && !markers[i].Exists {
			rows[ids[i]] = docstore.ScanRow{Path: "users/" + uid + "/conversations/" + ids[i], Fields: d.Fields, UpdateTime: d.UpdateTime}
		}
	}
	return rows, nil
}

func (s *Store) batchDetails(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, offset int, filters mcpDoc, rows map[string]docstore.ScanRow, budget *viewBudget) (mcpDoc, error) {
	items, missing, omitted := []mcpDoc{}, []string{}, []string{}
	out := mcpDoc{"truncated": false}
	q.Cursor, q.Offset = "", 0
	remaining := 53000
	for i, id := range q.IDs {
		r, found := rows[id]
		if !found || !batchVisible(r, id, q) {
			missing = append(missing, id)
			continue
		}
		if i < offset {
			continue
		}
		if len(omitted) != 0 {
			omitted = append(omitted, id)
			continue
		}
		q.ID = id
		item, err := s.batchDetail(tx, uid, q, r, budget)
		if errors.Is(err, ErrMissing) {
			missing = append(missing, id)
			continue
		}
		if err != nil {
			return nil, err
		}
		remaining -= mcpSize(item) + 2
		if remaining >= 0 {
			items = append(items, item)
			out["truncated"] = out["truncated"] == true || item["truncated"] == true
			continue
		}
		if len(items) == 0 {
			return nil, mcpoauth.ReadError(400, "Request fewer fields or a smaller transcript.")
		}
		out["truncated"] = true
		out["next_cursor"] = mcpoauth.ListCursor(uid, "get_conversations_by_ids", filters, mcpDoc{"offset": i})
		omitted = append(omitted, id)
	}
	out["conversations"], out["not_found"], out["omitted_ids"], out["next_ids"] = items, missing, omitted, omitted
	return out, nil
}

func batchVisible(r docstore.ScanRow, id string, q mcpoauth.ReadQuery) bool {
	row, err := storedProjection(r.Fields)
	return err == nil && (row.ID == "" || row.ID == id) && !playback.Quarantined(r.Fields) && mcpVisibleRow(row, q.Now)
}

func (s *Store) batchDetail(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, r docstore.ScanRow, budget *viewBudget) (mcpDoc, error) {
	row, card, err := s.prepareMCPDetail(tx, uid, q, r, budget)
	if errors.Is(err, ErrLocked) {
		return mcpDoc{"id": q.ID, "error": mcpDoc{"code": "paid_plan_required", "message": "A paid plan is required to access this conversation."}}, nil
	}
	if err != nil {
		return nil, err
	}
	item, err := s.mcpTranscript(uid, row, card, q)
	if err != nil {
		return nil, err
	}
	if selected, ok := item["conversation"].(mcpDoc); ok && (len(q.Fields) == 0 || slices.Contains(q.Fields, "transcript_truncated")) {
		selected["transcript_truncated"] = item["truncated"]
	}
	item["id"], item["truncated_fields"] = q.ID, []string{}
	return item, nil
}

func readCorrection(tx docstore.TenantReadTx, id string, budget *viewBudget) (mcpDoc, error) {
	if e := budget.charge(1); e != nil {
		return nil, e
	}
	var raw mcpDoc
	found, e := tx.Get([]string{"transcript_corrections", id}, &raw)
	if e != nil || !found {
		return nil, mcpoauth.ReadError(503, "Transcript corrections unavailable.")
	}
	return raw, nil
}
