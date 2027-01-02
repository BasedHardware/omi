package appswritestore

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"strconv"
)

const installScript = `
local changed = redis.call(ARGV[1],KEYS[1],ARGV[2])
if changed == 1 and ARGV[3] ~= '0' then
 local result = redis.pcall('INCRBY',KEYS[2],ARGV[3])
 if type(result) == 'table' and result.err then
  redis.call(ARGV[4],KEYS[1],ARGV[2])
  return result
 end
end
return changed`

// Install changes the counter only for a membership transition.
func (s Store) Install(id string, enable, count bool) (bool, error) {
	op, undo, delta := "SREM", "SADD", "-1"
	if enable {
		op, undo, delta = "SADD", "SREM", "1"
	}
	if !count {
		delta = "0"
	}
	_, n, err := s.Command("EVAL", installScript, "2", "users:"+s.UID+":enabled_plugins", "plugins:"+id+":installs", op, id, delta, undo)
	return n == 1, err
}

// Paid checks the exact expiring entitlement written by billing.
func (s Store) Paid(id string) (bool, error) {
	raw, _, err := s.Command("GET", "users:"+s.UID+":paid_apps:"+id)
	return raw != "", err
}

// reviewScript merges one review into the TTL'd copy of plugins_data/{id}/reviews. A missing
// key is never created: a blob holding only this reviewer would read as the whole set.
const reviewScript = `
local raw = redis.call('GET',KEYS[1])
if not raw then return 0 end
local reviews = {}
local ok, decoded = pcall(cjson.decode,raw)
if ok and type(decoded)=='table' then reviews=decoded end
reviews[ARGV[1]]=cjson.decode(ARGV[2])
redis.call('SET',KEYS[1],cjson.encode(reviews),'EX',ARGV[3])
return 1`

// ReviewsTTL bounds the review copy; Python's APP_REVIEWS_TTL_SECONDS is the same.
const ReviewsTTL = "21600"

func reviewKey(id string) string { return "plugins:" + id + ":reviews" }

// Reviews reads the cached review set, including score-only entries. A missing key is
// unknown, not empty: it is rebuilt from Firestore and cached, an empty set included.
func (s Store) Reviews(id string) (map[string]map[string]any, error) {
	raw, _, err := s.Command("GET", reviewKey(id))
	if err != nil {
		return nil, err
	}
	if raw == "" {
		all, _, err := s.fillReviews(id)
		return all, err
	}
	var all map[string]record
	if json.Unmarshal([]byte(raw), &all) != nil {
		all = nil
	}
	return all, nil
}

// fillReviews reads Firestore and stores the snapshot unless a writer got there first;
// stored reports whether this call stored it.
func (s Store) fillReviews(id string) (all map[string]record, stored bool, err error) {
	if all, err = s.FindReviews(id); err != nil {
		return nil, false, err
	}
	b := []byte("{}")
	if len(all) > 0 {
		if b, err = json.Marshal(all); err != nil {
			return nil, false, err
		}
	}
	key := reviewKey(id)
	_, n, err := s.Command("EVAL", FillReviewsScript, "3", key, key+":erasing", key+":erased", string(b), ReviewsTTL)
	return all, n == 1, err
}

// FillReviewsScript mirrors Python's _FILL_APP_REVIEWS_LUA. Reject snapshots containing
// erased reviewers even after the short wipe fence expires.
const FillReviewsScript = `
if redis.call('EXISTS', KEYS[1], KEYS[2]) > 0 then return 0 end
if redis.call('EXISTS', KEYS[3]) == 1 then
    for uid in pairs(cjson.decode(ARGV[1])) do
        if redis.call('SISMEMBER', KEYS[3], uid) == 1 then return 0 end
    end
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1`

// SaveReview commits Firestore first and strictly propagates mirror errors.
func (s Store) SaveReview(id, uid string, old, data record) error {
	reply := s.UID != uid
	if !valid(uid) || (!reply && (old["uid"] == s.UID || old["private"] == true)) {
		return errors.New("appswrite: forbidden review")
	}
	b, err := json.Marshal(data)
	if err != nil {
		return err
	}
	err = s.checked(id, old, reply, func(tx Tx) error { return tx.Set(data, apps, id, "reviews", uid) })
	if err != nil {
		return err
	}
	merge := func() (int64, error) {
		_, n, evalErr := s.Command("EVAL", reviewScript, "1", reviewKey(id), uid, string(b), ReviewsTTL)
		return n, evalErr
	}
	n, err := merge()
	if err != nil || n == 1 {
		return err
	}
	// No cached set: rebuild it from Firestore, which already holds this row. A writer that
	// filled it first wins the NX, and this review merges into theirs.
	_, stored, err := s.fillReviews(id)
	if err != nil || stored {
		return err
	}
	_, err = merge()
	return err
}

// usernameScript claims the 24h latch in front of the persona docs: it never overwrites
// another account's claim. Python's claim_username_latch is the same script.
const usernameScript = `
local current = redis.call('GET',KEYS[1])
if current and current ~= ARGV[1] then return 0 end
redis.call('SET',KEYS[1],ARGV[1],'EX',ARGV[3])
redis.call('SADD',KEYS[2],ARGV[2])
return 1`

// UsernameTTL matches Python's USERNAME_LATCH_TTL_SECONDS.
const UsernameTTL = "86400"

// usernameAttempts bounds the candidates of one generated name, base included. Each costs a
// Firestore query and a Redis call while the request waits.
const usernameAttempts = 100

// Username claims base, or with generate the first free numbered suffix of it. A name a
// persona of another account holds is taken even when its latch is missing; an explicit
// name that is taken returns "" and claims nothing, and so does a generated one when the first
// usernameAttempts candidates are all taken.
func (s Store) Username(base string, generate bool) (string, error) {
	for i := range usernameAttempts {
		name := base
		if i > 0 {
			name += strconv.Itoa(i)
		}
		owner, err := s.FindUsernameOwner(name)
		if err != nil {
			return "", err
		}
		claimed := int64(0)
		if owner == "" || owner == s.UID {
			if _, claimed, err = s.Command("EVAL", usernameScript, "2", "username:"+name+":uid", "uid:"+s.UID+":usernames", s.UID, name, UsernameTTL); err != nil {
				return "", err
			}
		}
		if claimed == 1 {
			return name, nil
		}
		if !generate {
			break
		}
	}
	return "", nil
}

const (
	catalog     = "get_public_approved_apps_data:v2"
	popularList = "get_popular_apps_data:v2"
)

func (s Store) invalidate(id string, approved, popular bool) error {
	keys := []string{"DEL", "apps:projection:v2:" + id}
	legacy := func(key string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(key)) }
	if approved {
		keys = append(keys, "cache:public_approved_apps:v3:zlib", legacy(catalog))
	}
	if popular {
		keys = append(keys, legacy(popularList))
	}
	if _, _, err := s.Command(keys...); err != nil {
		return err
	}
	if approved {
		if err := s.publish(catalog, catalog+":reviews=0", catalog+":reviews=1"); err != nil {
			return err
		}
	}
	if popular {
		return s.publish(popularList)
	}
	return nil
}

func (s Store) publish(keys ...string) error {
	b, err := json.Marshal(record{"event": "invalidate", "keys": keys, "timestamp": float64(s.Now.UnixMilli()) / 1000})
	if err != nil {
		return err
	}
	_, _, err = s.Command("PUBLISH", "cache_invalidation", string(b))
	return err
}
