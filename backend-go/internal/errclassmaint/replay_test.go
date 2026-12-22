package errclassmaint

import (
	"context"
	"errors"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestRedisReplayAfterFirstBatchReplyLost(t *testing.T) {
	t.Parallel()
	command, prefix := redisFixture(t)
	g := queuetest.Guarded(t, Tenant, "synthetic-tick")
	ctx := t.Context()
	now := time.Unix(1788711300, 0)
	fields := make([]string, redisBatch+1)
	var entries []rules.Observation
	for i := range fields {
		fields[i] = prefix + ":" + strconv.Itoa(i)
		entries = append(entries, rules.Observation{Fingerprint: fields[i], Level: "ERROR"})
	}
	// Only the two classes straddling the batch boundary should fire.
	first, last := fields[redisBatch-1], fields[redisBatch]
	for range 19 {
		entries = append(entries, entries[redisBatch-1], entries[redisBatch])
	}
	t.Cleanup(func() {
		cleanupCtx, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		if _, err := command(cleanupCtx, g, append([]string{"HDEL", baselineKey}, fields...)...); err != nil {
			t.Error(err)
		}
		if _, err := command(cleanupCtx, g, "DEL", alertPrefix+first, alertPrefix+last); err != nil {
			t.Error(err)
		}
	})
	store, err := NewRedisBaseline(command)
	if err != nil {
		t.Fatal(err)
	}
	snapshot, _, err := store.Load(ctx, g, fields)
	if err != nil {
		t.Fatal(err)
	}
	want := rules.Evaluate(entries, snapshot.Baseline, now)
	lost := errors.New("lost Redis reply")
	interrupted, err := NewRedisBaseline(func(ctx context.Context, g queue.Guarded, args ...string) ([]string, error) {
		if _, commandErr := command(ctx, g, args...); commandErr != nil {
			return nil, commandErr
		}
		return nil, lost
	})
	if err != nil {
		t.Fatal(err)
	}
	if ops, commitErr := interrupted.Commit(ctx, g, snapshot, want, now.Unix()); !errors.Is(commitErr, lost) || ops != 1 {
		t.Fatalf("first commit: ops=%d commitErr=%v", ops, commitErr)
	}
	partial, _, err := store.Load(ctx, g, fields)
	if err != nil {
		t.Fatal(err)
	}
	if len(partial.Baseline.Records) != redisBatch || !partial.Baseline.Alerted[first] || partial.Baseline.Alerted[last] {
		t.Fatalf("partial state: records=%d markers=%t/%t", len(partial.Baseline.Records), partial.Baseline.Alerted[first], partial.Baseline.Alerted[last])
	}
	retry := rules.Evaluate(entries, partial.Baseline, now)
	if len(retry.Fired) != 1 || retry.Fired[0].Fingerprint != last {
		t.Fatalf("retry firings: %+v", retry.Fired)
	}
	if _, commitErr := store.Commit(ctx, g, partial, retry, now.Unix()+1); commitErr != nil {
		t.Fatal(commitErr)
	}
	final, _, err := store.Load(ctx, g, fields)
	if err != nil {
		t.Fatal(err)
	}
	equalJSON(t, final.Baseline.Records, want.Records)
	markers := redisStatus(t, command, g, "return redis.call('MGET', KEYS[1], KEYS[2])", alertPrefix+first, alertPrefix+last)
	equalJSON(t, markers, []string{strconv.FormatInt(now.Unix(), 10), strconv.FormatInt(now.Unix()+1, 10)})
	if replay := rules.Evaluate(entries, final.Baseline, now); len(replay.Fired) != 0 {
		t.Fatalf("duplicate firings: %+v", replay.Fired)
	}
}
