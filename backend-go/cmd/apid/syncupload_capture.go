package main

import (
	"context"
	"encoding/json"
	"math"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Go session intake carries the same new-recording decision as default Home.
// No Home index is negotiated without a Home mode header.
func (b *batch) uploadV3() func(context.Context, docstore.Live) (bool, error) {
	env := homeEnv(os.LookupEnv)
	caches := homemode.NewCaches()
	exists := homemode.RedisExists(b.redis)
	stage, _ := env(homemode.EnvV3)
	return func(ctx context.Context, c docstore.Live) (bool, error) {
		if strings.EqualFold(strings.TrimSpace(stage), "off") {
			return false, nil
		}
		req := readmodel.ListRequest{Owner: c.Tenant(), Now: time.Now(), Statuses: []string{"processing", "completed"}}
		var yes bool
		err := b.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			facts := homemode.ReadFacts(ctx, tx, exists, caches, req, env)
			yes = facts.V3 && !facts.HeldOut
			return nil
		})
		return yes, err
	}
}

// Resolve once on the first staging lookup, before Intake's final admission
// fence. A committed replay and a handoff need no capture reads.
func (r *uploadReceipts) Lookup(ctx context.Context, a queue.Admitting, k session.IdempotencyKey) (session.Chunk, error) {
	if r.resolveV3 != nil {
		v3, err := r.resolveV3(ctx, a)
		if err != nil {
			return session.Chunk{}, err
		}
		r.v3, r.resolveV3 = v3, nil
	}
	return r.Store.Lookup(ctx, a, k)
}

// workerd stampCapture applies the separate capture header to new chunks.
// A reused chunk keeps its first capture facts.
func (r *uploadReceipts) AdmitUpload(ctx context.Context, a queue.Admitting, handle string, chunks []session.Chunk, details session.UploadDetails) ([]session.Chunk, bool, error) {
	if r.v3 || r.platform != "" || r.location != nil {
		for i := range chunks {
			if chunks[i].SessionID != "" {
				continue
			}
			var meta session.Metadata
			if err := json.Unmarshal(chunks[i].Metadata, &meta); err != nil {
				return nil, false, err
			}
			meta.ClientPlatform, meta.Geolocation = r.platform, r.location
			meta.V3 = r.v3 && (meta.Source == "omi" || meta.Source == "phone")
			raw, err := json.Marshal(meta)
			chunks[i].Metadata = raw
			if err != nil {
				return nil, false, err
			}
		}
	}
	return r.Store.AdmitUpload(ctx, a, handle, chunks, details)
}

// Restrict direct intake to resolved app payloads. Python owns coordinate
// enrichment, coercion of legacy shapes and larger worker capture headers.
func resolvedUploadPlace(raw string) *session.Geolocation {
	var fields map[string]any
	if len(raw) > 1024 || json.Unmarshal([]byte(raw), &fields) != nil {
		return nil
	}
	for key := range fields {
		if key != strings.ToLower(key) {
			return nil
		}
	}
	var place session.Geolocation
	if fields["latitude"] == nil || fields["longitude"] == nil || json.Unmarshal([]byte(raw), &place) != nil {
		return nil
	}
	if place.GooglePlaceID == nil || *place.GooglePlaceID == "" || math.Abs(place.Latitude) > 90 || math.Abs(place.Longitude) > 180 || place.Accuracy != nil && *place.Accuracy < 0 {
		return nil
	}
	if place.CaptureSource != nil {
		switch *place.CaptureSource {
		case "current_position", "last_known_position", "manual", "integration":
		default:
			return nil
		}
	}
	if place.CapturedAt != nil {
		*place.CapturedAt = place.CapturedAt.Truncate(time.Microsecond)
	}
	return &place
}
