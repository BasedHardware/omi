package listenbatch

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Same keys, nonce, TTLs and writer-local pending set as
// backend/database/conversation_epoch.py. A script invocation is atomic.
const bumpScript = `
local value = redis.call('GET', KEYS[1])
local nonce, counter = nil, nil
if value then nonce, counter = string.match(value, '^(%w+):(%d+)$') end
if not nonce then nonce = ARGV[1]; counter = 0 end
counter = tonumber(counter) + 1
redis.call('SET', KEYS[1], nonce .. ':' .. counter, 'EX', 3600)
if ARGV[2] == 'pre' then
  redis.call('SADD', KEYS[2], ARGV[3])
  redis.call('PEXPIRE', KEYS[2], 60000)
else
  redis.call('SREM', KEYS[2], ARGV[3])
end
return counter
`

func randomID() string {
	var id [16]byte
	rand.Read(id[:])
	return hex.EncodeToString(id[:])
}

// The outer bracket runs once, even if Firestore retries the transaction.
// A missing Redis hint must never turn a committed write into an apparent
// failure. The post-bump has its own bounded lifetime after cancellation.
func bracket(ctx context.Context, client *redisx.Client, key string, missed func(), commit func() error) error {
	token := randomID()
	bump := func(parent context.Context, phase string) {
		bounded, cancel := context.WithTimeout(parent, 500*time.Millisecond)
		defer cancel()
		_, err := client.Do(bounded, "EVAL", bumpScript, "2", "listen:conv_epoch:"+key, "listen:conv_epoch_pending:"+key, randomID(), phase, token)
		if err != nil {
			missed()
		}
	}
	bump(ctx, "pre")
	defer bump(context.WithoutCancel(ctx), "post")
	return commit()
}
