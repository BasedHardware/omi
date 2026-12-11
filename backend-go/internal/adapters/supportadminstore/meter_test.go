package supportadminstore

import (
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestEnforcementMetersOnRedis(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	uid, ok := supportadmin.ParseTarget(redistest.Unique(t, "owner"))
	if !ok {
		t.Fatal("invalid fixture owner")
	}
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	meter, err := NewMeter(client, clock.Fixed{T: now}, true, 60)
	if err != nil {
		t.Fatal(err)
	}
	for _, seed := range []struct {
		speech, hash string
		age          time.Duration
		ms           string
	}{
		{"fair_use:v2:speech:realtime:", "fair_use:v2:bucket:realtime:", time.Hour, "100"},
		{"fair_use:v2:speech:sync_fresh:", "fair_use:v2:bucket:sync_fresh:", 30 * time.Hour, "200"},
		{"fair_use:speech:", "fair_use:bucket:", 100 * time.Hour, "300"},
		{"fair_use:v2:speech:sync_backfill:", "fair_use:v2:bucket:sync_backfill:", time.Hour, "10000"},
		{"fair_use:v2:speech:realtime:", "fair_use:v2:bucket:realtime:", 8 * 24 * time.Hour, "10000"},
	} {
		stamp := now.Add(-seed.age).Unix()
		bucket := strconv.FormatInt(stamp/60, 10)
		if _, err := client.Do(t.Context(), "ZADD", seed.speech+uid.String(), strconv.FormatInt(stamp, 10), bucket); err != nil {
			t.Fatal(err)
		}
		if _, err := client.Do(t.Context(), "HSET", seed.hash+uid.String(), bucket, seed.ms); err != nil {
			t.Fatal(err)
		}
	}
	call := apitest.CallForTest(t, "")
	if got := meter.Speech(t.Context(), call, uid); got != (supportadmin.Speech{Daily: 100, ThreeDay: 300, Weekly: 600}) {
		t.Fatalf("rolling speech %+v", got)
	}
	if err := client.SetEX(t.Context(), "fair_use:dg_budget:"+uid.String()+":20261211", "74", time.Minute); err != nil {
		t.Fatal(err)
	}
	if used := meter.DGBudget(t.Context(), call, uid); used != 74 {
		t.Fatalf("daily budget spent %d", used)
	}
	key := "fair_use:stage:" + uid.String()
	if err := client.SetEX(t.Context(), key, "restrict", time.Minute); err != nil {
		t.Fatal(err)
	}
	if err := meter.Invalidate(t.Context(), call, uid); err != nil {
		t.Fatal(err)
	}
	if _, found, err := client.Get(t.Context(), key); err != nil || found {
		t.Fatalf("state cache exists %v, err %v", found, err)
	}
}
