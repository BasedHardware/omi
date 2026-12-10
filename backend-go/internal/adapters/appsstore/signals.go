package appsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Installs reads each app's install counter, floored at zero.
func (s *Store) Installs(ctx context.Context, call apix.Call, ids []string) (map[string]int64, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	return s.installs(ctx, ids)
}

func (s *Store) installs(ctx context.Context, ids []string) (map[string]int64, error) {
	values, err := s.many(ctx, ids, func(id string) string { return "plugins:" + id + ":installs" })
	if err != nil {
		return nil, err
	}
	counts := make(map[string]int64, len(ids))
	for i, id := range ids {
		count, parseErr := strconv.ParseInt(strings.TrimSpace(values[i].Str), 10, 64)
		if values[i].Nil || parseErr != nil {
			count = 0
		}
		counts[id] = max(0, count)
	}
	return counts, nil
}

// Reviews reads each app's stored reviews in stored order.
func (s *Store) Reviews(ctx context.Context, call apix.Call, ids []string) (map[string][]rules.ReviewEntry, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	return s.reviews(ctx, ids)
}

func (s *Store) reviews(ctx context.Context, ids []string) (map[string][]rules.ReviewEntry, error) {
	values, err := s.many(ctx, ids, func(id string) string { return "plugins:" + id + ":reviews" })
	if err != nil {
		return nil, err
	}
	reviews := make(map[string][]rules.ReviewEntry, len(ids))
	for i, id := range ids {
		if !values[i].Nil {
			reviews[id] = reviewEntries(values[i].Str)
		}
	}
	return reviews, nil
}

// many reads one key per id with MGET, a bounded batch at a time, and returns the replies
// in the ids' order.
func (s *Store) many(ctx context.Context, ids []string, key func(id string) string) ([]redisx.Value, error) {
	values := make([]redisx.Value, 0, len(ids))
	for start := 0; start < len(ids); start += keysPerRead {
		chunk := ids[start:min(start+keysPerRead, len(ids))]
		args := make([]string, 0, len(chunk)+1)
		args = append(args, "MGET")
		for _, id := range chunk {
			args = append(args, key(id))
		}
		reply, err := s.redis.Do(ctx, args...)
		if err != nil {
			return nil, signalsDown(err)
		}
		if len(reply.Items) != len(chunk) {
			return nil, signalsDown(&redisx.CallError{Kind: redisx.KindRejected, Code: "UNEXPECTED"})
		}
		values = append(values, reply.Items...)
	}
	return values, nil
}

// reviewEntries decodes a stored reviews object, keeping the members' order: the rating is
// summed in that order and the reviews are listed in it. A value that is not a JSON object
// has no reviews.
func reviewEntries(raw string) []rules.ReviewEntry {
	decoder := json.NewDecoder(bytes.NewReader([]byte(raw)))
	if open, err := decoder.Token(); err != nil || open != json.Delim('{') {
		return nil
	}
	var entries []rules.ReviewEntry
	for decoder.More() {
		key, err := decoder.Token()
		reviewer, isText := key.(string)
		if err != nil || !isText {
			return nil
		}
		var value any
		if err := decoder.Decode(&value); err != nil {
			return nil
		}
		// A member that is not an object is kept with no fields: it still counts as a review.
		fields, isObject := value.(map[string]any)
		if !isObject {
			fields = nil
		}
		entries = append(entries, rules.ReviewEntry{Reviewer: reviewer, Fields: fields})
	}
	return entries
}

// Usage reads a public app's cached usage counters. Python recounts from Firestore when a
// counter is absent or zero; that count is not built here (docs/ports/apps-catalog/requests),
// so the miss is refused.
func (s *Store) Usage(ctx context.Context, call apix.Call, appID string) (appscatalog.Usage, error) {
	if err := call.Err(); err != nil {
		return appscatalog.Usage{}, err
	}
	money, err := s.cachedNumber(ctx, "apps:"+appID+":money_made")
	if err != nil {
		return appscatalog.Usage{}, err
	}
	count, err := s.cachedNumber(ctx, "apps:"+appID+":usage_count")
	if err != nil {
		return appscatalog.Usage{}, err
	}
	if money == 0 || count == 0 {
		return appscatalog.Usage{}, appscatalog.ErrUsageUncounted
	}
	return appscatalog.Usage{MoneyMade: money, Count: int64(count)}, nil
}

// cachedNumber reads a JSON number; an absent key or another value is zero.
func (s *Store) cachedNumber(ctx context.Context, key string) (float64, error) {
	raw, present, err := s.redis.Get(ctx, key)
	if err != nil {
		return 0, signalsDown(err)
	}
	var number float64
	if !present || !decodes(raw, &number) {
		return 0, nil
	}
	return number, nil
}

// decodes reports whether raw is JSON of into's shape, filling it when it is.
func decodes(raw string, into any) bool { return json.Unmarshal([]byte(raw), into) == nil }
