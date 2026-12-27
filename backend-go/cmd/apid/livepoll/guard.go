package livepoll

import (
	"encoding/json"
	"maps"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func editReader(clk clock.Clock, codec crypt.Codec, zones *rowfacts.ZoneCache) func(docstore.TenantReadTx, string, convwrite.Edit, bool) (time.Time, map[string]any, error) {
	return func(tx docstore.TenantReadTx, uid string, e convwrite.Edit, render bool) (time.Time, map[string]any, error) {
		// The edit guard reads the requested row itself. No sync redirect or detail projection.
		snaps, err := tx.GetPaths([]string{"conversations", e.ID})
		if err != nil {
			return time.Time{}, nil, err
		}
		snap := snaps[0]
		if !snap.Exists || len(snap.Fields) == 0 || readmodel.Quarantined(snap.Fields) {
			return time.Time{}, nil, convwrite.ErrMissing
		}
		r := readmodel.Stored{ID: e.ID, Fields: snap.Fields, UpdateTime: snap.UpdateTime}
		if render {
			if err = withPhotos(tx, uid, r.Fields, clk.Now()); err != nil {
				return time.Time{}, nil, err
			}
		}
		// A star is user curation. Apply it before row preparation derives
		// discarded, using the raw revision fenced by the eventual write.
		if e.Starred != nil {
			r.Fields["starred"] = *e.Starred
		}
		data, err := prepare(tx, uid, r, clk, codec, zones)
		if err == nil && e.Title != nil {
			// Prepare the new title from the same raw revision as the versioned patch.
			heading, ok := r.Fields["structured"].(map[string]any)
			if !ok {
				heading = map[string]any{}
			}
			heading["title"] = *e.Title
			r.Fields["structured"], r.Fields["user_title"], r.Fields["summary_due_at"] = heading, *e.Title, nil
			data, err = prepare(tx, uid, r, clk, codec, zones)
		}
		return snap.UpdateTime, data, err
	}
}

func allowed(tx docstore.TenantReadTx, uid string, data map[string]any) (bool, error) {
	pairing := maps.Clone(data)
	delete(pairing, "v3_audio_erased")
	delete(pairing, "v3_audio_purge_pending")
	return disclosure.New(tx, uid).Allowed(pairing)
}

// All current paid plans have unlimited transcription. Promotions apply before expiry.
func paid(user map[string]any, now time.Time) (bool, error) {
	sub, err := rules.EffectiveSubscription(user, now, false)
	if err != nil || !sub.Active {
		return false, err
	}
	plan, err := sub.ValidPlan(now, nil)
	return plan != "" && plan != rules.Basic, err
}

func hidden(tx docstore.TenantReadTx, e convwrite.Edit, payload string, data map[string]any, now time.Time) bool {
	rule, ok := historygate.ParseSettings(payload)
	if !ok || !rule.Hide || !historygate.Old(rule, data, now) {
		return false
	}
	client := historygate.ClientOf(rule, e.Platform, e.Version)
	if client == historygate.ClientOld {
		return false
	}
	var user map[string]any
	if _, err := tx.Get(nil, &user); err != nil || !historygate.Applies(rule, user, now) {
		return false
	}
	if client == historygate.ClientReady {
		return true
	}
	ready := false
	err := tx.StreamChildren(docstore.Stream{Collection: "client_devices", Fields: []string{"platform", "app_version"}, Limit: 200}, func(d docstore.ScanRow) (bool, error) {
		ready = historygate.ClientOf(rule, d.Fields["platform"], d.Fields["app_version"]) == historygate.ClientReady
		return !ready, nil
	})
	return err == nil && ready
}

func renderCard(data map[string]any, now time.Time, hold bool) (json.RawMessage, error) {
	if hold {
		if err := homeproject.CardHold(data, now); err != nil {
			return nil, err
		}
	}
	return convwire.Encode(readmodel.Served(data))
}
func stageEdit(tx *docstore.Tx, uid, id string, fields map[string]any, version time.Time) error {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return err
	}
	return conversations.StageSyncBind(tx, finalization.Ref{Owner: uid, ID: id}, ref, fields, version)
}
func readParts(tx docstore.TenantReadTx, id string, m map[string]any) ([]any, error) {
	keys, ok := m["parts"].([]any)
	if !ok {
		return nil, storedcodec.ErrUndecodable
	}
	parts := make([]any, 0, len(keys))
	for _, raw := range keys {
		key, ok := raw.(string)
		if !ok {
			return nil, storedcodec.ErrUndecodable
		}
		var part map[string]any
		if _, err := tx.Get([]string{"conversations", id, "transcript_parts", key}, &part); err != nil {
			return nil, err
		}
		parts = append(parts, part["blob"])
	}
	return parts, nil
}

func prepare(tx docstore.TenantReadTx, uid string, row readmodel.Stored, clk clock.Clock, codec crypt.Codec, zones *rowfacts.ZoneCache) (readmodel.Row, error) {
	now := clk.Now()
	transcript := storedcodec.Transcript(codec, uid, row.Fields, func(m map[string]any) ([]any, error) { return readParts(tx, row.ID, m) })
	if transcript.Outcome == "unavailable" {
		return nil, storedcodec.ErrUndecodable
	}
	facts := rowfacts.New(tx, uid, codec, clk, zones, nil)
	facts.SuggestableVoices = voicefacts.New(tx, uid, codec, clk, nil)
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(codec, uid, raw, compressed)
	}
	row.Fields["updated_at"] = row.UpdateTime
	data, ok, err := rowprep.Prepare(row, transcript, uid, codec, reveal, facts, now)
	if err != nil {
		return nil, err
	}
	if !ok {
		return nil, convwrite.ErrMissing
	}
	return data, nil
}

func withPhotos(tx docstore.TenantReadTx, uid string, data map[string]any, now time.Time) error {
	id, ok := data["id"].(string)
	if !ok {
		return nil
	}
	photos, isList := data["photos"].([]any)
	if len(photos) == 0 && (isList || data["photos"] == nil) {
		data["photos"] = []any{}
		if data["has_photos"] == false {
			return nil
		}
		src := convstore.New(tx, uid, &readmodel.Budget{MaxDocuments: math.MaxInt})
		var err error
		photos, err = src.Photos(id)
		if err != nil {
			return err
		}
		data["photos"] = photos
	}
	for _, raw := range photos {
		if photo, ok := raw.(map[string]any); ok {
			if _, present := photo["created_at"]; !present {
				photo["created_at"] = now
			}
		}
	}
	return nil
}
