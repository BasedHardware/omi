package actionitemstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// shareTTL is how long a task share link and its acceptance set live.
const shareTTL = 30 * 24 * time.Hour

// Share is the unit's task share.
type Share = actionitems.Share

// storedShare is the Redis form of a share, the one Python reads and writes.
type storedShare struct {
	UID         string   `json:"uid"`
	DisplayName string   `json:"display_name"`
	TaskIDs     []string `json:"task_ids"`
}

func shareKey(token string) string { return "task_share:" + token }

// PutShare stores a new share under a fresh random token and returns the token.
func (s *Store) PutShare(ctx context.Context, call apix.Call, displayName string, taskIDs []string) (string, error) {
	token := randomHex()
	data, err := json.Marshal(storedShare{UID: call.Tenant(), DisplayName: displayName, TaskIDs: taskIDs})
	if err != nil {
		return "", err
	}
	if err := s.redis.SetEX(ctx, shareKey(token), string(data), shareTTL); err != nil {
		return "", err
	}
	return token, nil
}

// GetShare reads a share by token. found is false when the link expired or never existed.
// An unanswered read is an error: Python reports it as an expired link, which tells a person
// that a working link is gone.
func (s *Store) GetShare(ctx context.Context, _ apix.Call, token string) (share Share, found bool, err error) {
	return s.loadShare(ctx, token)
}

func (s *Store) loadShare(ctx context.Context, token string) (Share, bool, error) {
	raw, ok, err := s.redis.Get(ctx, shareKey(token))
	if err != nil {
		return Share{}, false, errors.Join(ErrGrantReadUnavailable, err)
	}
	if !ok {
		return Share{}, false, nil
	}
	share, ok := decodeShare(raw)
	return share, ok, nil
}

// decodeShare reads a stored share. A value nobody can read names no task: it is absent.
func decodeShare(raw string) (Share, bool) {
	var stored storedShare
	if json.Unmarshal([]byte(raw), &stored) != nil || stored.UID == "" {
		return Share{}, false
	}
	return Share(stored), true
}

// AcceptShare records that the caller accepted the share. first is true only for the
// caller's first acceptance of this token; the check and the mark are one Redis command, so
// two concurrent accepts cannot both be first.
func (s *Store) AcceptShare(ctx context.Context, call apix.Call, token string) (first bool, err error) {
	key := shareKey(token) + ":accepted"
	reply, err := s.redis.Do(ctx, "SADD", key, call.Tenant())
	if err != nil {
		return false, errors.Join(ErrShareUnavailable, err)
	}
	if reply.Int != 1 {
		return false, nil
	}
	if _, err := s.redis.Expire(ctx, key, shareTTL); err != nil {
		return true, errors.Join(ErrShareUnavailable, err)
	}
	return true, nil
}

// UndoAcceptShare removes the caller's acceptance mark, so the caller can retry an accept
// that copied nothing. It runs on its own deadline: the request may already be cancelled.
func (s *Store) UndoAcceptShare(ctx context.Context, call apix.Call, token string) error {
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), releaseLimit)
	defer cancel()
	_, err := s.redis.Do(cleanup, "SREM", shareKey(token)+":accepted", call.Tenant())
	return err
}

// ReadGranted rechecks the token so the metadata used for attribution and
// the rows read under the owner's deletion fence refer to the same grant.
func (s *Store) ReadGranted(ctx context.Context, _ apix.Call, token string, share Share) ([]rules.Fields, error) {
	rows, err := s.docs.ReadGrantedActionItems(ctx, token, func(ctx context.Context, token string) (docstore.ActionItemGrant, error) {
		stored, ok, err := s.loadShare(ctx, token)
		if err != nil || !ok || stored.UID != share.UID || stored.DisplayName != share.DisplayName || !slices.Equal(stored.TaskIDs, share.TaskIDs) {
			return docstore.ActionItemGrant{}, ErrGrantReadUnavailable
		}
		return docstore.ActionItemGrant{Owner: stored.UID, TaskIDs: stored.TaskIDs}, nil
	}, func(row map[string]any) bool { return rules.Admit(true, row) != rules.AccessMissing })
	if err != nil {
		return nil, errors.Join(ErrGrantReadUnavailable, err)
	}
	out := make([]rules.Fields, len(rows))
	for i, row := range rows {
		if row.Exists {
			out[i] = rules.Fields(row.Fields)
		}
	}
	return out, nil
}
