// Package speakerpicker binds recording reads to the conversation read model.
package speakerpicker

import (
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func disabled(v string) bool {
	switch strings.ToLower(strings.TrimSpace(v)) {
	case "0", "off", "no", "false":
		return true
	}
	return false
}

// Bind uses the same row preparation in the server and replay.
func Bind(s *speakerstailstore.Store, getenv func(string) string) {
	s.RenameDisabled = disabled(getenv("RECORDING_SPEAKER_RENAME_ENABLED"))
	s.RepeatsDisabled = disabled(getenv("CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE"))
	reviewers := strings.Split(getenv("MARKETPLACE_APP_REVIEWERS"), ",")
	s.PickerRows = func(tx docstore.TenantReadTx, owner string, q speakerstail.PickerQuery, rule string) speakerstailstore.PickerRows {
		facts := rowfacts.New(tx, owner, s.Codec, s.Clock, rowfacts.NewZoneCache(1), nil)
		facts.SuggestableVoices = voicefacts.New(tx, owner, s.Codec, s.Clock, nil)
		src := convstore.New(tx, owner, &readmodel.Budget{MaxDocuments: math.MaxInt})
		reveal := func(raw any, compressed bool) (any, error) {
			return storedcodec.RevealJSON(s.Codec, owner, raw, compressed)
		}
		now := s.Clock.Now()
		prepare := func(id string, m map[string]any) (map[string]any, error) {
			stored, err := photoID(m)
			if err != nil {
				return nil, err
			}
			if stored != "" {
				photos, photoErr := src.Photos(stored)
				if photoErr != nil {
					return nil, photoErr
				}
				m["photos"] = photos
			}
			t := storedcodec.Transcript(s.Codec, owner, m, func(manifest map[string]any) ([]any, error) {
				return parts(tx, manifest)
			})
			r, present, err := rowprep.Prepare(readmodel.Stored{ID: id, Fields: m}, t, owner, s.Codec, reveal, facts, now)
			if !present || err != nil {
				return map[string]any{}, err
			}
			return r, nil
		}
		for _, uid := range reviewers {
			if strings.TrimSpace(uid) == owner {
				rule = ""
				break
			}
		}
		return speakerstailstore.PickerRows{Prepare: prepare, Hidden: history(tx, q, rule, now)}
	}
}

// Only a relevance discard needs the result of the legacy photo lookup.
func photoID(m map[string]any) (string, error) {
	if _, present := m["id"]; !present || m["has_photos"] == false {
		return "", nil
	}
	if photos, ok := m["photos"].([]any); ok && len(photos) > 0 {
		return "", nil
	}
	stored, ok := m["id"].(string)
	if !ok || !docstore.StorableID(stored) {
		return "", docstore.ErrPath
	}
	if decision, ok := m["relevance_decision"].(map[string]any); ok && decision["verdict"] == "discard" && m["discarded"] != true {
		return stored, nil
	}
	return "", nil
}

func parts(tx docstore.TenantReadTx, manifest map[string]any) ([]any, error) {
	id, valid := manifest["conversation_id"].(string)
	if !valid {
		return nil, storedcodec.ErrUndecodable
	}
	keys, ok := manifest["parts"].([]any)
	if !ok {
		return nil, storedcodec.ErrUndecodable
	}
	paths := make([][]string, len(keys))
	for i, raw := range keys {
		key, ok := raw.(string)
		if !ok {
			return nil, storedcodec.ErrUndecodable
		}
		paths[i] = []string{"conversations", id, "transcript_parts", key}
	}
	if len(paths) == 0 {
		return []any{}, nil
	}
	snapshots, err := tx.GetPaths(paths...)
	if err != nil {
		return nil, err
	}
	blobs := make([]any, len(snapshots))
	for i, part := range snapshots {
		blobs[i] = part.Fields["blob"]
	}
	return blobs, nil
}

func history(tx docstore.TenantReadTx, q speakerstail.PickerQuery, rule string, now time.Time) func(map[string]any) bool {
	settings, ok := historygate.ParseSettings(rule)
	client := historygate.ClientOf(settings, q.Platform, q.Version)
	var checked, applies bool
	return func(m map[string]any) bool {
		if !ok || !settings.Hide || client == historygate.ClientOld || !historygate.Old(settings, m, now) {
			return false
		}
		if checked {
			return applies
		}
		checked = true
		var user map[string]any
		if _, err := tx.Get(nil, &user); err != nil || !historygate.Applies(settings, user, now) {
			return false
		}
		applies = client == historygate.ClientReady
		if !applies {
			err := tx.StreamChildren(docstore.Stream{Collection: "client_devices", Fields: []string{"platform", "app_version"}, Limit: 200}, func(doc docstore.ScanRow) (bool, error) {
				applies = historygate.ClientOf(settings, doc.Fields["platform"], doc.Fields["app_version"]) == historygate.ClientReady
				return !applies, nil
			})
			if err != nil {
				applies = false
			}
		}
		return applies
	}
}
