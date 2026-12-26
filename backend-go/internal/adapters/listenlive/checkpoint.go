package listenlive

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Stop records the disconnect advisory. The recording stays in progress
// until the independent quiet or processing owner takes it.
func (r *Replay) Stop(ctx context.Context, reason string) error {
	return r.transact(ctx, nil, func(tx *docstore.Tx, ref docstore.Ref, _ row, _ *transcript) error {
		return tx.Update(ref, row{"external_data.conversation_finalization_reason": reason})
	})
}

// Checkpoint reuses a prior receipt before asking the socket to drain.
// A provider checkpoint is not evidence of audio custody.
func (r *Replay) Checkpoint(ctx context.Context, redis *redisx.Client, id string, flush func(context.Context) (int, error)) (string, error) {
	if redis == nil {
		return "", ErrFenced
	}
	key := "end_checkpoint:" + r.b.Owner + ":" + id
	bounded, cancel := context.WithTimeout(ctx, 3850*time.Millisecond)
	defer cancel()
	lookup, stop := context.WithTimeout(bounded, 150*time.Millisecond)
	previous, ok, err := redis.Get(lookup, key)
	stop()
	if err == nil && ok && previous != "" {
		var prior map[string]any
		if json.Unmarshal([]byte(previous), &prior) != nil || prior["conversation_id"] != r.b.Conversation {
			return "", ErrFenced
		}
		status, valid := prior["status"].(string)
		if !valid {
			return "", ErrFenced
		}
		return status, nil
	}
	count, err := flush(bounded)
	status := "drained"
	if errors.Is(err, errors.ErrUnsupported) {
		status = "unsupported"
	} else if err != nil {
		status = "timeout"
	}
	if err = r.CheckOwner(ctx); err != nil {
		return "", err
	}
	var through any = float64(r.accepted) / 16000
	if r.custom {
		through = nil
	}
	data, err := json.Marshal(row{"status": status, "conversation_id": r.b.Conversation, "through_s": through, "segments": count})
	if err != nil {
		return "", err
	}
	if status == "drained" {
		if err = redis.SetEX(bounded, key, string(data), 600*time.Second); err != nil {
			return "timeout", nil
		}
	} else {
		retry, release := context.WithTimeout(ctx, 150*time.Millisecond)
		defer release()
		_, err = redis.SetNX(retry, key, string(data), 600*time.Second)
		if err != nil {
			return "timeout", nil
		}
	}
	return status, nil
}
