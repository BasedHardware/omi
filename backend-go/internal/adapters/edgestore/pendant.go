package edgestore

import (
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func pendantRows(tx *docstore.Tx, ref docstore.Ref, newest bool) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: "conversations", Orders: []docstore.ScanOrder{{Field: "created_at", Descending: newest}}, DocumentIDDescending: newest, Limit: 100,
		Fields: []string{"source", "created_at", "finished_at", "recorded_end", "client_platform", "recording_pieces", "v3_recording_ids", "pre_pairing_quarantined", "home_hidden_reason"}}
	if newest {
		scan.Filters = []docstore.Filter{{Field: "source", Operator: "in", Value: []string{"omi", "friend"}}}
		scan.Limit = 5
	}
	return tx.ScanChildren(ref, scan)
}

func pendantEnd(d map[string]any) time.Time {
	end, ok := d["created_at"].(time.Time)
	if !ok || d["source"] != "omi" && d["source"] != "friend" || d["pre_pairing_quarantined"] == true || d["home_hidden_reason"] == "pre_account_untrusted_capture" {
		return time.Time{}
	}
	for _, k := range []string{"finished_at", "recorded_end"} {
		if t, valid := d[k].(time.Time); valid && t.After(end) {
			end = t
		}
	}
	return end
}

func phone(d map[string]any) bool {
	return d["client_platform"] == "ios" || d["client_platform"] == "android"
}

func recordings(d map[string]any) []string {
	var ids []string
	add := func(raw any) {
		if id, ok := raw.(string); ok && id != "" && !slices.Contains(ids, id) {
			ids = append(ids, id)
		}
	}
	if worded, ok := d["v3_recording_ids"].([]any); ok {
		for _, v := range worded {
			add(v)
		}
	}
	if pieces, ok := d["recording_pieces"].([]any); ok {
		for _, v := range pieces {
			if piece, valid := v.(map[string]any); valid {
				add(piece["recording_id"])
			}
		}
	}
	return ids
}

func relayed(tx *docstore.Tx, uid string, ids []string, all bool) (bool, error) {
	for _, id := range ids {
		ref, err := docstore.Doc("users", uid, "conversations", id)
		if err != nil {
			return false, err
		}
		var d map[string]any
		found, err := tx.Get(ref, &d)
		if err != nil {
			return false, err
		}
		proven := found && (d["source"] == "omi" || d["source"] == "friend") && phone(d)
		if proven != all {
			return proven, nil
		}
	}
	return all && len(ids) > 0, nil
}

func firstEnd(tx *docstore.Tx, ref docstore.Ref, uid string) (time.Time, error) {
	rows, err := pendantRows(tx, ref, false)
	if err != nil {
		return time.Time{}, err
	}
	attempts := 0
	for _, r := range rows {
		end := pendantEnd(r.Fields)
		if end.IsZero() {
			continue
		}
		proven := phone(r.Fields)
		if !proven && attempts < 5 {
			attempts++
			ids := recordings(r.Fields)
			if len(ids) <= 8 {
				proven, err = relayed(tx, uid, ids, true)
				if err != nil {
					return time.Time{}, err
				}
			}
		}
		if proven {
			return end.Truncate(time.Second), nil
		}
	}
	return time.Time{}, nil
}

func pendantHistory(tx *docstore.Tx, ref docstore.Ref, uid string, proof, first bool) (edge.PendantHistory, error) {
	var h edge.PendantHistory
	rows, err := pendantRows(tx, ref, true)
	if err != nil {
		return h, err
	}
	var ids []string
	for _, r := range rows {
		end := pendantEnd(r.Fields)
		if end.IsZero() {
			continue
		}
		if h.Last.IsZero() && proof {
			ids = recordings(r.Fields)
		}
		if end.After(h.Last) {
			h.Last = end
		}
		h.Proven = h.Proven || phone(r.Fields)
	}
	if proof && !h.Proven {
		h.Proven, err = relayed(tx, uid, ids[:min(len(ids), 3)], false)
		if err != nil || !h.Proven {
			return h, err
		}
	}
	if first && !h.Last.IsZero() {
		h.First, err = firstEnd(tx, ref, uid)
	}
	return h, err
}
