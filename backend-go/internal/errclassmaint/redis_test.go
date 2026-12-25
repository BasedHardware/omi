package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func redisFixture(t *testing.T) (RedisCommand, string) {
	t.Helper()
	client := redistest.Open(t, os.Getenv)
	fp := redistest.Unique(t, "synthetic-fp:")
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		for _, cmd := range [][]string{{"HDEL", "errclass:baseline", fp}, {"DEL", "errclass:alerted:" + fp}} {
			if _, err := client.Do(ctx, cmd...); err != nil {
				t.Error(err)
			}
		}
	})
	return func(ctx context.Context, g queue.Guarded, args ...string) ([]string, error) {
		if err := g.Err(); err != nil {
			return nil, err
		}
		value, err := client.Do(ctx, args...)
		if err != nil {
			return nil, err
		}
		out := make([]string, len(value.Items))
		for i, item := range value.Items {
			if item.Nil || item.Items != nil {
				return nil, errors.New("unexpected Redis response")
			}
			out[i] = item.Str
		}
		return out, nil
	}, fp
}

func redisStatus(t *testing.T, command RedisCommand, g queue.Guarded, expr string, keys ...string) []string {
	t.Helper()
	args := append([]string{"EVAL", expr, strconv.Itoa(len(keys))}, keys...)
	out, err := command(t.Context(), g, args...)
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func TestRedisPythonKeyspaceAndTTLs(t *testing.T) {
	t.Parallel()
	command, fp := redisFixture(t)
	store, newErr := NewRedisBaseline(command)
	if newErr != nil {
		t.Fatal(newErr)
	}
	g := queuetest.Guarded(t, Tenant, "test-tick")
	now := time.Unix(1788711300, 0)
	bucket := now.Unix() / 3600
	// A JSON row in the existing Python shape, and no alert marker.
	row := fmt.Sprintf(`{"buckets":{"%d":19},"first_seen":1788711000,"label":"legacy","level":"ERROR"}`, bucket)
	if _, err := command(t.Context(), g, "HSET", "errclass:baseline", fp, row); err != nil {
		t.Fatal(err)
	}
	s, ops, err := store.Load(t.Context(), g, []string{fp})
	if err != nil || ops != 1 || s.Baseline.Alerted[fp] || s.Baseline.Records[fp].Buckets[bucket] != 19 {
		t.Fatalf("Python row load: %+v, ops=%d, err=%v", s.Baseline, ops, err)
	}
	entries := make([]rules.Observation, 20)
	for i := range entries {
		entries[i] = rules.Observation{Fingerprint: fp, Label: "current", Level: "ERROR", Service: "backend-sync"}
	}
	result := rules.Evaluate(entries, s.Baseline, now)
	if len(result.Fired) != 1 || result.Fired[0].FirstSeen != 1788711000 {
		t.Fatalf("expected new alert preserving first_seen: %+v", result)
	}
	if ops, commitErr := store.Commit(t.Context(), g, s, result, now.Unix()); commitErr != nil || ops != 1 {
		t.Fatalf("commit: ops=%d err=%v", ops, commitErr)
	}
	persisted := redisStatus(t, command, g, `return {redis.call('HGET', KEYS[1], KEYS[2]),
redis.call('GET', KEYS[3]), tostring(redis.call('TTL', KEYS[1])), tostring(redis.call('TTL', KEYS[3]))}`,
		"errclass:baseline", fp, "errclass:alerted:"+fp)
	if persisted[1] != strconv.FormatInt(now.Unix(), 10) {
		t.Fatalf("incorrect alert marker: %v", persisted)
	}
	var got rules.Record
	if decodeErr := json.Unmarshal([]byte(persisted[0]), &got); decodeErr != nil {
		t.Fatal(decodeErr)
	}
	equalJSON(t, got, result.Records[fp])
	checkTTL(t, persisted[2], 9*24*3600)
	checkTTL(t, persisted[3], 6*3600)
	s, _, err = store.Load(t.Context(), g, []string{fp})
	if err != nil || !s.Baseline.Alerted[fp] {
		t.Fatalf("marker did not dedupe: %+v %v", s.Baseline, err)
	}
	deduped := rules.Evaluate(entries, s.Baseline, now)
	if len(deduped.Fired) != 0 {
		t.Fatalf("recent alert fired again: %+v", deduped.Fired)
	}
	// Shorten only this marker, then verify another ordinary write cannot refresh it.
	redisStatus(t, command, g, `return {tostring(redis.call('EXPIRE', KEYS[1], 90))}`, "errclass:alerted:"+fp)
	if _, commitErr := store.Commit(t.Context(), g, s, deduped, now.Unix()); commitErr != nil {
		t.Fatal(commitErr)
	}
	ttl := redisStatus(t, command, g, `return {tostring(redis.call('TTL', KEYS[1]))}`, "errclass:alerted:"+fp)
	checkTTL(t, ttl[0], 90)
	redisStatus(t, command, g, `return {tostring(redis.call('PEXPIREAT', KEYS[1], 1))}`, "errclass:alerted:"+fp)
	after, _, err := store.Load(t.Context(), g, []string{fp})
	if err != nil || after.Baseline.Alerted[fp] {
		t.Fatalf("expired marker still dedupes: %+v %v", after.Baseline, err)
	}
}

func checkTTL(t *testing.T, value string, want int) {
	t.Helper()
	ttl, err := strconv.Atoi(value)
	if err != nil || ttl > want || ttl < want-2 {
		t.Fatalf("TTL %q, want close to %d", value, want)
	}
}

func TestRedisConcurrentSnapshotRejectsLostUpdate(t *testing.T) {
	t.Parallel()
	command, fp := redisFixture(t)
	store, newErr := NewRedisBaseline(command)
	if newErr != nil {
		t.Fatal(newErr)
	}
	g := queuetest.Guarded(t, Tenant, "test-tick")
	now := time.Unix(1788711300, 0)
	s, _, err := store.Load(t.Context(), g, []string{fp})
	if err != nil {
		t.Fatal(err)
	}
	var runners sync.WaitGroup
	outcomes := make([]error, 2)
	for i := range outcomes {
		runners.Go(func() {
			result := rules.Result{Records: map[string]rules.Record{fp: {
				FirstSeen: now.Unix(), Level: "ERROR", Buckets: map[int64]int{now.Unix() / 3600: 20 + i},
			}}, Fired: []rules.Alert{{Fingerprint: fp}}}
			_, outcomes[i] = store.Commit(t.Context(), g, s, result, now.Unix())
		})
	}
	runners.Wait()
	successes := 0
	for _, err := range outcomes {
		if err == nil {
			successes++
		} else if !errors.Is(err, errBaseline) {
			t.Fatal(err)
		}
	}
	if successes != 1 {
		t.Fatalf("stale snapshots committed %d times, want one: %v", successes, outcomes)
	}
	state, _, err := store.Load(t.Context(), g, []string{fp})
	if err != nil || !state.Baseline.Alerted[fp] {
		t.Fatalf("missing winning alert marker: %+v %v", state.Baseline, err)
	}
}

func TestRedisMultiBatch(t *testing.T) {
	t.Parallel()
	command, fp := redisFixture(t)
	store, newErr := NewRedisBaseline(command)
	if newErr != nil {
		t.Fatal(newErr)
	}
	g := queuetest.Guarded(t, Tenant, "test-tick")
	fields := make([]string, redisBatch+1)
	for i := range fields {
		fields[i] = fp + ":" + strconv.Itoa(i)
	}
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		args := append([]string{"EVAL", `return {tostring(redis.call('HDEL', KEYS[1], unpack(ARGV)))}`, "1", baselineKey}, fields...)
		if _, err := command(ctx, g, args...); err != nil {
			t.Error(err)
		}
	})
	s, loadOps, err := store.Load(t.Context(), g, fields)
	if err != nil {
		t.Fatal(err)
	}
	result := rules.Result{Records: make(map[string]rules.Record)}
	for _, field := range fields {
		result.Records[field] = rules.Record{FirstSeen: 123, Level: "ERROR", Buckets: map[int64]int{1: 2}}
	}
	commitOps, err := store.Commit(t.Context(), g, s, result, 123)
	if err != nil || loadOps != 2 || commitOps != 2 {
		t.Fatalf("multi-batch operations: load=%d commit=%d err=%v", loadOps, commitOps, err)
	}
	reloaded, _, err := store.Load(t.Context(), g, fields)
	if err != nil {
		t.Fatal(err)
	}
	equalJSON(t, reloaded.Baseline.Records, result.Records)
}
