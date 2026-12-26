package appsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"path"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
		entries := reviewEntries(values[i].Str)
		if values[i].Nil {
			// The key is a TTL'd copy of plugins_data/{id}/reviews; a missing one is unknown, not empty.
			if entries, err = s.loadReviews(ctx, id); err != nil {
				return nil, err
			}
		}
		if len(entries) > 0 || !values[i].Nil {
			reviews[id] = entries
		}
	}
	return reviews, nil
}

// reviewsTTL matches Python's APP_REVIEWS_TTL_SECONDS.
const reviewsTTL = "21600"

// fillReviewsScript is Python's _FILL_APP_REVIEWS_LUA: a rebuild stores
// its Firestore snapshot only while no account-wipe fence is up and no writer filled the key.
const fillReviewsScript = `
if redis.call('EXISTS',KEYS[2])==1 then return 0 end
if redis.call('SET',KEYS[1],ARGV[1],'EX',ARGV[2],'NX') then return 1 end
return 0`

// loadReviews reads one app's reviews in document-id order, as Python's rebuild does, and
// caches them unless a writer filled the key first. An app with no reviews is cached as {}
// so catalog builds do not re-read it. A failed cache write is counted, not returned.
func (s *Store) loadReviews(ctx context.Context, id string) ([]rules.ReviewEntry, error) {
	parent, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return nil, err
	}
	var entries []rules.ReviewEntry
	stored := map[string]any{}
	for after := ""; ; {
		rows, scanErr := s.docs.ScanGlobalChildren(ctx, parent, docstore.GroupScan{
			Collection: "reviews", AfterPath: after, Limit: keysPerRead,
			Fields: []string{"score", "review", "username", "response", "rated_at", "updated_at", "responded_at", "uid"},
		})
		if scanErr != nil {
			return nil, scanErr
		}
		for _, row := range rows {
			reviewer := path.Base(row.Path)
			fields, isObject := pythonForm(row.Fields).(map[string]any)
			if !isObject {
				fields = nil
			}
			entries = append(entries, rules.ReviewEntry{Reviewer: reviewer, Fields: fields})
			stored[reviewer] = fields
		}
		if len(rows) < keysPerRead {
			break
		}
		after = rows[len(rows)-1].Path
	}
	b, err := json.Marshal(stored)
	if err != nil {
		return nil, err
	}
	key := "plugins:" + id + ":reviews"
	if _, err := s.redis.Do(ctx, "EVAL", fillReviewsScript, "2", key, key+":erasing", string(b), reviewsTTL); err != nil {
		s.cacheWriteFailures.Add(1)
	}
	return entries, nil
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

// decodes reports whether raw is JSON of into's shape, filling it when it is.
func decodes(raw string, into any) bool { return json.Unmarshal([]byte(raw), into) == nil }
