package chatwritestore

import (
	"crypto/rand"
	"encoding/json"
	"fmt"
	"time"
)

// Submit atomically consumes the authenticated owner's pending call.
// Eval is the caller's context-bound redisx.Do integer projection.
func Submit(uid, id, result string, eval func(...string) (int64, error)) (bool, error) {
	const script = `if redis.call('EXISTS',KEYS[1]) == 0 then return 0 end
 redis.call('SETEX',KEYS[2],ARGV[1],ARGV[2])
 redis.call('DEL',KEYS[1])
 return 1`
	suffix := uid + ":" + id
	n, err := eval("EVAL", script, "2", "device_tool_inflight:"+suffix, "device_tool_result:"+suffix, "600", result)
	return n == 1, err
}

// Share stores the ordered references under an unpredictable UUID4 capability.
func Share(uid, name string, ids []string, set func(string, string, time.Duration) error) (string, error) {
	if name == "" {
		name = "Someone"
	}
	data, err := json.Marshal(Fields{"uid": uid, "display_name": name, "message_ids": ids})
	if err != nil {
		return "", err
	}
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = b[6]&15 | 64
	b[8] = b[8]&63 | 128
	token := fmt.Sprintf("%x", b)
	return token, set("chat_share:"+token, string(data), 30*24*time.Hour)
}
