package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountEdge(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	maps, err := edgestore.NewMaps(edgestore.MapsConfig{Origin: edgestore.MapsOrigin})
	if err != nil {
		return Mount{}, err
	}
	unit := edge.Unit(edge.Ports{
		Flags:    edgestore.NewFlags(edgestore.FlagsConfig{VersionKey: edgestore.FlagsVersionKey}, k.Clock, k.Log),
		Trends:   edgestore.NewTrends(k.Docs, k.Docs),
		MapCache: edgestore.NewMapCache(k.Redis, k.Log),
		Maps:     maps,
		Metrics:  edgestore.NewMetrics(nil),
		Clock:    k.Clock,
		Config:   edge.Config{FlagsMaxAge: edge.DefaultFlagsMaxAge},
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
