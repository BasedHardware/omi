package inboxwire

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Match database/voice_chat_wake.py: only consumers create or extend capture.
// The publisher uses XADD NOMKSTREAM MAXLEN 64 after persisting a message.
const openVoice = `
if redis.call('EXISTS',KEYS[1]) == 0 then
  redis.call('XADD',KEYS[1],'0-1','init','1')
end
redis.call('EXPIRE',KEYS[1],120)
return 1`

// ReadStream leases a chat or agent stream and reads up to 64 wake notices.
func ReadStream(ctx context.Context, redis *redisx.Client, key, after string, deadline time.Time) (string, []string, error) {
	if _, err := redis.Do(ctx, "EVAL", openVoice, "1", key); err != nil {
		return "", nil, err
	}
	ms := time.Until(deadline).Milliseconds()
	// Redis BLOCK 0 never returns.
	if ms <= 0 {
		return "", nil, context.DeadlineExceeded
	}
	reply, err := redis.Do(ctx, "XREAD", "COUNT", "64", "BLOCK", strconv.FormatInt(ms, 10), "STREAMS", key, after)
	if err != nil {
		return "", nil, err
	}
	return voiceRows(reply, key, after)
}

func voiceRows(reply redisx.Value, key, after string) (string, []string, error) {
	invalid := errors.New("malformed voice stream")
	if reply.Nil {
		return after, nil, nil
	}
	if len(reply.Items) != 1 || len(reply.Items[0].Items) != 2 || reply.Items[0].Items[0].Str != key {
		return "", nil, invalid
	}
	rows := reply.Items[0].Items[1].Items
	if len(rows) == 0 || len(rows) > 64 {
		return "", nil, invalid
	}
	ids := make([]string, 0, len(rows))
	for _, row := range rows {
		if len(row.Items) != 2 || row.Items[0].Str == "" {
			return "", nil, invalid
		}
		after = row.Items[0].Str
		fields := row.Items[1].Items
		if len(fields) == 0 || len(fields)%2 != 0 {
			return "", nil, invalid
		}
		for i := 0; i < len(fields); i += 2 {
			if fields[i].Str == "id" {
				ids = append(ids, fields[i+1].Str)
			}
		}
	}
	return after, ids, nil
}
