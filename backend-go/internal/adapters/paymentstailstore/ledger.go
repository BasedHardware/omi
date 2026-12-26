package paymentstailstore

import (
	"context"
	"crypto/rand"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const lease = 2 * time.Minute

func busy() error {
	return &paymentstail.ProviderError{Status: 409, Detail: "A plan change is already in progress."}
}

// Begin claims a durable operation under the owner. Monthly switches also share a Redis lock.
func (s *Store) Begin(ctx context.Context, c apix.Call, key string, monthly bool) (paymentstail.Receipt, error) {
	r := paymentstail.Receipt{Key: key, Token: rand.Text()}
	ref, err := docstore.Doc("users", c.Tenant(), "paymentstail_receipts", key)
	if err != nil {
		return r, err
	}
	err = s.fenced(ctx, c, func(tx *docstore.Tx) error {
		var old row
		found, e := tx.Get(ref, &old)
		if e != nil {
			return e
		}
		r.Result = field[[]byte](old, "result")
		if len(r.Result) > 0 {
			return nil
		}
		if monthly && s.Redis == nil {
			return errors.New("paymentstail: missing lock service")
		}
		now := s.Clock.Now()
		// Our own token means that the commit landed and its reply was lost.
		if found && field[string](old, "token") != r.Token && field[time.Time](old, "until").After(now) {
			return busy()
		}
		return tx.Set(ref, row{"token": r.Token, "until": now.Add(lease)})
	})
	if err != nil || !monthly || len(r.Result) > 0 {
		return r, err
	}
	r.Monthly = true
	locked, e := s.Redis.Claim(ctx, lockKey(c), r.Token, lease)
	if e != nil || !locked {
		r.Monthly = false
		if releaseErr := s.Finish(ctx, c, r, nil); releaseErr != nil {
			return r, releaseErr
		}
		if e != nil {
			return r, e
		}
		return r, busy()
	}
	return r, nil
}

func lockKey(c apix.Call) string { return "users:" + c.Tenant() + ":monthly_switch_lock" }

// Finish uses compare-and-set for both stores so a late worker cannot release its successor.
func (s *Store) Finish(ctx context.Context, c apix.Call, r paymentstail.Receipt, result []byte) error {
	ref, err := docstore.Doc("users", c.Tenant(), "paymentstail_receipts", r.Key)
	if err != nil {
		return err
	}
	err = s.fenced(ctx, c, func(tx *docstore.Tx) error {
		var current row
		if _, e := tx.Get(ref, &current); e != nil {
			return e
		}
		if field[string](current, "token") != r.Token {
			return busy()
		}
		return tx.Set(ref, row{"result": result, "until": s.Clock.Now()})
	})
	if r.Monthly {
		_, releaseErr := s.Redis.Do(ctx, "EVAL", "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end", "1", lockKey(c), r.Token)
		return errors.Join(err, releaseErr)
	}
	return err
}

// ClaimPush atomically acquires a service delivery lease or returns the previous outcome.
func (s *Store) ClaimPush(ctx context.Context, c apix.Call, key string) (paymentstail.Receipt, error) {
	r := paymentstail.Receipt{Key: key, Token: rand.Text()}
	if c.Principal().Class != apix.AuthInternalOIDC || s.Redis == nil {
		return r, errors.New("paymentstail: missing service authority")
	}
	if err := c.Err(); err != nil {
		return r, err
	}
	const claim = `
local old = redis.call('get', KEYS[1])
if old then return old end
redis.call('set', KEYS[1], ARGV[1], 'EX', 120)
return ''`
	v, err := s.Redis.Do(ctx, "EVAL", claim, "1", "paymentstail:rtdn:"+key, "busy:"+r.Token)
	if err != nil {
		return r, err
	}
	if v.Str == "" {
		return r, nil
	}
	prior, ok := strings.CutPrefix(v.Str, "done:")
	if !ok || prior == "" {
		return r, errors.New("paymentstail: push in progress")
	}
	r.Result = []byte(prior)
	return r, nil
}

// FinishPush only allows the current holder to publish or release the outcome.
func (s *Store) FinishPush(ctx context.Context, c apix.Call, r paymentstail.Receipt, status string) error {
	if c.Principal().Class != apix.AuthInternalOIDC || s.Redis == nil {
		return errors.New("paymentstail: missing service authority")
	}
	if err := c.Err(); err != nil {
		return err
	}
	const finish = `
if redis.call('get',KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == '' then return redis.call('del',KEYS[1]) end
redis.call('set',KEYS[1],'done:' .. ARGV[2],'EX',604800)
return 1`
	v, err := s.Redis.Do(ctx, "EVAL", finish, "1", "paymentstail:rtdn:"+r.Key, "busy:"+r.Token, status)
	if err != nil {
		return err
	}
	if v.Int != 1 {
		return errors.New("paymentstail: push lease expired")
	}
	return nil
}
