package livepoll

import (
	"encoding/json"
	"errors"
	"maps"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/detailread"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func stageEdit(tx *docstore.Tx, uid, id string, fields map[string]any, version time.Time) error {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return err
	}
	return conversations.StageSyncBind(tx, finalization.Ref{Owner: uid, ID: id}, ref, fields, version)
}

func resolveRow(tx docstore.TenantReadTx, uid, id string, now time.Time, follow bool) (readmodel.Stored, error) {
	src := convstore.New(tx, uid, &readmodel.Budget{MaxDocuments: math.MaxInt})
	// Edits do not follow sync redirects. The mutation guard checks pairing only,
	// without the detail route's audio visibility filters.
	absent := func(r readmodel.Stored) bool {
		delete(r.Fields, "sync_merged_into")
		return storedcodec.BlobAbsent(r)
	}
	allowed := func(fields map[string]any) (bool, error) {
		pairing := maps.Clone(fields)
		delete(pairing, "v3_audio_erased")
		delete(pairing, "v3_audio_purge_pending")
		return disclosure.New(tx, uid).Allowed(pairing)
	}
	if follow {
		absent = storedcodec.BlobAbsent
		allowed = disclosure.New(tx, uid).Allowed
	}
	row, err := detailread.Resolve(src, uid, readmodel.DetailQuery{ID: id}, now, absent, allowed)
	if refusal, ok := errors.AsType[detailread.RefusalError](err); ok {
		switch refusal.Status {
		case 402:
			return row, convwrite.ErrLocked
		case 503:
			return row, convwrite.ErrRecovery
		default:
			return row, convwrite.ErrMissing
		}
	}
	if errors.Is(err, readmodel.ErrMarkerUnread) || errors.Is(err, disclosure.ErrUnread) || errors.Is(err, disclosure.ErrPairingUnknown) {
		return row, convwrite.ErrMarkers
	}
	return row, err
}

func editReader(clk clock.Clock, codec crypt.Codec, zones *rowfacts.ZoneCache) func(docstore.TenantReadTx, string, string, bool, bool) (time.Time, json.RawMessage, error) {
	return func(tx docstore.TenantReadTx, uid, id string, render, hold bool) (time.Time, json.RawMessage, error) {
		now := clk.Now()
		row, err := resolveRow(tx, uid, id, now, false)
		if err != nil {
			return time.Time{}, nil, err
		}
		data, err := prepare(tx, uid, row, clk, codec, zones)
		if err != nil {
			return time.Time{}, nil, err
		}
		if !render {
			return row.UpdateTime, nil, nil
		}
		if hold {
			if err = homeproject.CardHold(data, now); err != nil {
				return time.Time{}, nil, err
			}
		}
		body, err := convwire.Encode(readmodel.Served(data))
		return row.UpdateTime, body, err
	}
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
