package supportadminstore

import (
	"context"
	"errors"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Meter projects the same rolling Redis counters as fair-use enforcement.
type Meter struct {
	redis         *redisx.Client
	clock         clock.Clock
	enabled       bool
	bucketSeconds int64
}

// NewMeter binds the enforcement counter configuration.
func NewMeter(redis *redisx.Client, c clock.Clock, enabled bool, bucketSeconds int64) (*Meter, error) {
	if c == nil || bucketSeconds <= 0 || (enabled && redis == nil) {
		return nil, errors.New("supportadmin: invalid fair-use meter configuration")
	}
	return &Meter{redis: redis, clock: c, enabled: enabled, bucketSeconds: bucketSeconds}, nil
}

type meterKeys struct{ speech, bucket string }

// Speech reads live and transitional counters, excluding backfill and custom STT.
func (m *Meter) Speech(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) supportadmin.Speech {
	var total supportadmin.Speech
	if !m.enabled || call.Err() != nil {
		return total
	}
	owner := uid.String()
	now := m.clock.Now().Unix()
	for _, keys := range []meterKeys{
		{"fair_use:v2:speech:realtime:" + owner, "fair_use:v2:bucket:realtime:" + owner},
		{"fair_use:v2:speech:sync_fresh:" + owner, "fair_use:v2:bucket:sync_fresh:" + owner},
		{"fair_use:speech:" + owner, "fair_use:bucket:" + owner},
	} {
		if err := m.addSpeech(ctx, keys, now, &total); err != nil {
			break
		}
	}
	return total
}

func (m *Meter) addSpeech(ctx context.Context, keys meterKeys, now int64, total *supportadmin.Speech) error {
	const day = 86400
	members, err := m.redis.Do(ctx, "ZRANGEBYSCORE", keys.speech, strconv.FormatInt(now-7*day, 10), "+inf")
	if err != nil || len(members.Items) == 0 {
		return err
	}
	args := []string{"HMGET", keys.bucket}
	for _, member := range members.Items {
		args = append(args, member.Str)
	}
	values, err := m.redis.Do(ctx, args...)
	if err != nil {
		return err
	}
	for i, value := range values.Items {
		if value.Nil || i >= len(members.Items) {
			continue
		}
		bucket, bucketErr := strconv.ParseInt(members.Items[i].Str, 10, 64)
		ms, msErr := strconv.ParseInt(value.Str, 10, 64)
		if err := errors.Join(bucketErr, msErr); err != nil {
			return err
		}
		total.Weekly += ms
		if bucket*m.bucketSeconds >= now-3*day {
			total.ThreeDay += ms
		}
		if bucket*m.bucketSeconds >= now-day {
			total.Daily += ms
		}
	}
	return nil
}

// DGBudget returns the currently consumed milliseconds for this UTC day.
func (m *Meter) DGBudget(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) (int64, bool) {
	if !m.enabled || call.Err() != nil {
		return 0, false
	}
	key := "fair_use:dg_budget:" + uid.String() + ":" + m.clock.Now().UTC().Format("20060102")
	value, exists, err := m.redis.Get(ctx, key)
	if err != nil || !exists {
		return 0, err == nil
	}
	n, err := strconv.ParseInt(value, 10, 64)
	if err != nil {
		return 0, false
	}
	return n, true
}

// Invalidate drops the committed stage from the shared enforcement cache.
func (m *Meter) Invalidate(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) error {
	if m.redis == nil {
		return errors.New("supportadmin: fair-use cache unavailable")
	}
	if err := call.Err(); err != nil {
		return err
	}
	_, err := m.redis.Del(ctx, "fair_use:stage:"+uid.String())
	return err
}
