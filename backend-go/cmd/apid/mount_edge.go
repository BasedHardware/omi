package main

import (
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// errEdgeFlagStore is why edge does not mount where a flag store is configured.
var errEdgeFlagStore = errors.New("edge: OMI_FLAGS_FIRESTORE_PROJECT is set and the builder carries no flag " +
	"database to read it from (docs/ports/edge/requests/apid-flag-store.md)")

// mountEdge mounts the edge unit: health, the static map proxy, metrics, the retired client
// contracts, the proactivity stubs, client flags and trends. The keys are Python's own
// (routers/metrics.py:14, utils/static_map.py:343, utils/omi_flags.py:252,
// database/omi_flags.py:51-57).
//
// Two of its ports wait on the builder (docs/ports/edge/requests/):
//   - The flag store is a second Firestore database. With no flag project the unit answers
//     as Python does for an unconfigured store. With one, it refuses to mount: serving every
//     client "no flags" from a deployment that configures a store would turn flags off.
//   - The builder has no metrics registry, so GET /metrics answers 500 to a caller holding
//     the secret, never an empty exposition.
//
// Trend topics wait on a docstore read of a non-tenant child collection; until then
// GET /v1/trends answers 500 when a category exists.
func mountEdge(b *builder) (apix.Unit, error) {
	metricsSecret, _ := b.Env("METRICS_SECRET")
	mapsKey, _ := b.Env("GOOGLE_MAPS_API_KEY")
	holdBuild, _ := b.Env("MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD")
	flagProject, _ := b.Env("OMI_FLAGS_FIRESTORE_PROJECT")
	_, _ = b.Env("OMI_FLAGS_FIRESTORE_DATABASE")

	if strings.TrimSpace(flagProject) != "" {
		return apix.Unit{}, errEdgeFlagStore
	}
	maps, err := edgestore.NewMaps(edgestore.MapsConfig{Origin: edgestore.MapsOrigin, Key: mapsKey})
	if err != nil {
		return apix.Unit{}, err
	}
	return edge.Unit(edge.Ports{
		Flags:    edgestore.NewFlags(edgestore.FlagsConfig{VersionKey: edgestore.FlagsVersionKey}, b.Clock, b.Log),
		Trends:   edgestore.NewTrends(b.Docs, nil),
		MapCache: edgestore.NewMapCache(b.Redis, b.Log),
		Maps:     maps,
		Metrics:  edgestore.NewMetrics(nil),
		Clock:    b.Clock,
		Config: edge.Config{
			MetricsSecret: metricsSecret, HoldIOSMinBuild: holdBuild, FlagsMaxAge: edge.DefaultFlagsMaxAge,
		},
	}), nil
}
