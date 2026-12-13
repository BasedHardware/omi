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

const reviewScript = `
local raw = redis.call('GET',KEYS[1])
local reviews = {}
if raw then
 local ok, decoded = pcall(cjson.decode,raw)
 if ok and type(decoded)=='table' then reviews=decoded end
end
reviews[ARGV[1]]=cjson.decode(ARGV[2])
redis.call('SET',KEYS[1],cjson.encode(reviews))
return 1`

func reviewKey(id string) string { return "plugins:" + id + ":reviews" }

// Reviews reads the persistent JSON mirror, including score-only entries.
func (s Store) Reviews(id string) (map[string]map[string]any, error) {
	raw, _, err := s.Command("GET", reviewKey(id))
	var all map[string]record
	if raw != "" && json.Unmarshal([]byte(raw), &all) != nil {
		all = nil
	}
	return all, err
}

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
	_, _, err = s.Command("EVAL", reviewScript, "1", reviewKey(id), uid, string(b))
	return err
}

const usernameScript = `
if ARGV[3]=='1' and redis.call('EXISTS',KEYS[1])==1 then return 0 end
redis.call('SET',KEYS[1],ARGV[1])
redis.call('SADD',KEYS[2],ARGV[2])
return 1`

// Username atomically reserves the next suffix for generated handles.
func (s Store) Username(base string, generate bool) (string, error) {
	flag := "0"
	if generate {
		flag = "1"
	}
	for i := 0; ; i++ {
		name := base
		if i > 0 {
			name += strconv.Itoa(i)
		}
		_, n, err := s.Command("EVAL", usernameScript, "2", "username:"+name+":uid", "uid:"+s.UID+":usernames", s.UID, name, flag)
		if err != nil || n == 1 {
			return name, err
		}
	}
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
