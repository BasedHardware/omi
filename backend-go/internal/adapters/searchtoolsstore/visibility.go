package searchtoolsstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// reader is the part of docstore.TenantReadTx the visibility reads use.
type reader interface {
	StreamChildren(docstore.Stream, func(docstore.ScanRow) (bool, error)) error
	CountChildren(string, ...docstore.Filter) (int64, error)
}

// The filtered queries in conversation_visibility_counts.count_hidden
// don't depend on the folder or star. Read them once for all tiles.
type exclusions struct {
	starred   int64
	folders   map[string]int64
	seen      map[string]bool
	remaining int
}

func (e *exclusions) count(tx docstore.TenantReadTx, id string) any {
	if e == nil {
		return nil
	}
	match, n := eq("starred", true), e.starred
	if id != "" {
		match, n = eq("folder_id", id), e.folders[id]
	}
	total, err := tx.CountChildren("conversations", eq("discarded", false), match)
	return tile(total-n, err)
}

func (e *exclusions) subtract(r docstore.ScanRow, recording bool) {
	f := r.Fields
	if f["discarded"] != false {
		return
	}
	if !recording {
		if e.seen[r.Path] || pyvalue.Truthy(f["recording"]) {
			return
		}
		e.seen[r.Path] = true
	}
	if f["starred"] == true || !recording && pyvalue.Truthy(f["starred"]) {
		e.starred++
	}
	if id := str(f["folder_id"]); id != "" {
		e.folders[id]++
	}
}

func held(f fields) bool {
	// Query already restricts expires_at to a future number.
	for _, k := range []string{"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set"} {
		if pyvalue.Truthy(f[k]) {
			return false
		}
	}
	return true
}

func (e *exclusions) scan(tx reader, q docstore.Stream, recording, pending bool) bool {
	allowed := e.remaining
	if recording {
		allowed = min(allowed, 10000)
	}
	q.Limit = allowed + 1
	err := tx.StreamChildren(q, func(r docstore.ScanRow) (bool, error) {
		allowed--
		e.remaining--
		if !pending || held(r.Fields) {
			e.subtract(r, recording)
		}
		return false, nil
	})
	return err == nil && allowed >= 0
}

func (e *exclusions) scanQuarantineGeo(tx reader, collection string, ok bool) (bool, map[string]bool, bool, error) {
	// Places also reads the quarantine streams, each capped at what is left of
	// the budget; a capped stream leaves places unknown. The second marker
	// applies to places only.
	geo := map[string]bool{}
	marks := []docstore.Filter{
		eq("pre_pairing_quarantined", true),
		eq("home_hidden_reason", "pre_account_untrusted_capture"),
	}
	for i, mark := range marks {
		scan := docstore.Stream{
			Collection: collection,
			Filters:    []docstore.Filter{mark},
			Fields:     []string{"discarded", "starred", "folder_id", "recording", "geolocation.latitude"},
			Limit:      max(0, e.remaining) + 1,
		}
		allowed := scan.Limit - 1
		capped := false
		err := tx.StreamChildren(scan, func(r docstore.ScanRow) (bool, error) {
			allowed--
			if i == 0 && ok {
				e.remaining--
				ok = e.remaining >= 0
				e.subtract(r, false)
			}
			loc, mapped := r.Fields["geolocation"].(fields)
			if mapped && r.Fields["recording"] != true && loc["latitude"] != nil {
				geo[r.Path] = true
			}
			capped = allowed < 0
			return capped, nil
		})
		if err != nil {
			return ok && i != 0, geo, false, err
		}
		if capped {
			return ok, geo, true, nil
		}
	}
	return ok, geo, false, nil
}

func visibility(tx reader, now float64) (*exclusions, any) {
	e := &exclusions{remaining: 20000, folders: map[string]int64{}, seen: map[string]bool{}}
	q := docstore.Stream{Collection: "conversations", Fields: []string{"discarded", "starred", "folder_id", "recording"}}
	q.Filters = []docstore.Filter{eq("recording", true), eq("discarded", false)}
	ok := e.scan(tx, q, true, false)
	// Python charges one extra probe when holds exist. A single bounded
	// stream supplies the same rows, with no repeated first document.
	pending := docstore.Filter{Field: "sync_bridge_pending.expires_at", Operator: ">", Value: now}
	if ok {
		q.Filters = []docstore.Filter{eq("deleted", true), eq("discarded", false)}
		ok = e.scan(tx, q, false, false)
	}
	var geo map[string]bool
	var capped bool
	var geoErr error
	ok, geo, capped, geoErr = e.scanQuarantineGeo(tx, q.Collection, ok)
	var place any
	if geoErr == nil && !capped {
		n, err := excluding(tx, q.Collection, "recording", docstore.Filter{Field: "geolocation.latitude", Operator: "!=", Value: nil})
		place = tile(max(0, n-int64(len(geo))), err)
	}
	if ok {
		q.Filters = []docstore.Filter{{Field: "dream_duplicate_of", Operator: ">", Value: ""}}
		ok = e.scan(tx, q, false, false)
	}
	if ok {
		q.Filters = []docstore.Filter{pending}
		q.Fields = append(q.Fields, "sync_relevance_user_kept", "has_photos", "photos", "user_title", "folder_user_set")
		before := e.remaining
		ok = e.scan(tx, q, false, true) && (e.remaining == before || e.remaining > 0)
	}
	if !ok {
		return nil, place
	}
	return e, place
}
