package livepoll

import (
	"maps"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Unlike edits, finalization accepts a recording, but only when disclose(capture=True)
// would return the original row. A projected interval is never an authority.
func bindStatus(s *convwritestore.Store, codec crypt.Codec, zones *rowfacts.ZoneCache) {
	s.StatusRow = func(tx docstore.TenantReadTx, uid, id string, photos bool) (map[string]any, error) {
		src := convstore.New(tx, uid, &readmodel.Budget{MaxDocuments: math.MaxInt})
		row, found, err := src.Get(id)
		if err != nil {
			return nil, convwrite.ErrMarkers
		}
		if !found || readmodel.Quarantined(row.Fields) {
			return nil, convwrite.ErrMissing
		}
		if deleted, e := src.Tombstoned(id); e != nil {
			return nil, convwrite.ErrMarkers
		} else if deleted {
			return nil, convwrite.ErrMissing
		}
		fields := maps.Clone(row.Fields)
		if fields["recording"] != true {
			delete(fields, "v3_audio_purge_pending")
		}
		if shown, e := disclosure.New(tx, uid).Allowed(fields); e != nil {
			return nil, convwrite.ErrMarkers
		} else if !shown {
			return nil, convwrite.ErrMissing
		}
		if err = captureAllowed(src, row.Fields); err != nil {
			return nil, err
		}
		if err = locked(src, row.Fields, s.Clock.Now()); err != nil {
			return nil, err
		}
		if err = loadPhotos(src, id, row.Fields, photos); err != nil {
			return nil, err
		}
		return prepare(tx, uid, row, s.Clock, codec, zones)
	}
}

func loadPhotos(src readmodel.Source, id string, row map[string]any, photos bool) error {
	if !photos {
		return nil
	}
	items, e := src.Photos(id)
	if len(items) > 0 {
		row["photos"] = items
	}
	return e
}

func captureAllowed(src readmodel.Source, fields map[string]any) error {
	if raw, exists := fields["deleted_spans"]; exists {
		if spans, ok := raw.([]any); !ok || len(spans) > 0 {
			return convwrite.ErrMissing
		}
	}
	raw, exists := fields["claims"]
	if !exists || fields["recording"] != true {
		return nil
	}
	claims, ok := raw.([]any)
	if !ok {
		return convwrite.ErrMissing
	}
	for _, v := range claims {
		claim, ok := v.(map[string]any)
		if !ok {
			return convwrite.ErrMissing
		}
		id, ok := claim["conversation_id"].(string)
		if !ok || id == "" || strings.Contains(id, "/") {
			return convwrite.ErrMissing
		}
		if gone, err := src.Tombstoned(id); err != nil {
			return convwrite.ErrMarkers
		} else if gone {
			return convwrite.ErrMissing
		}
	}
	return nil
}

func locked(src readmodel.Source, fields map[string]any, now time.Time) error {
	if fields["is_locked"] == true {
		if fields["processing_deferred"] != true {
			active, paid, e := src.Subscription(now)
			if e != nil || active && paid {
				return convwrite.ErrRecovery
			}
		}
		return convwrite.ErrLocked
	}
	return nil
}
