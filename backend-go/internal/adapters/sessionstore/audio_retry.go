package sessionstore

import (
	"cmp"
	"context"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
)

type audioKey struct {
	uid, id string
}

type audioRetry struct {
	uid, id string
	at      time.Time
	written time.Time
}

const (
	audioRetryPageMax  = 128
	audioRetryCacheMax = 4096
)

func (w *audioWalk) forgetRetry(uid, id string) {
	k := audioKey{uid: uid, id: id}
	w.mu.Lock()
	delete(w.place.retries, k)
	delete(w.pending.retries, k)
	if w.claiming != nil {
		if w.forgotten == nil {
			w.forgotten = make(map[audioKey]struct{})
		}
		w.forgotten[k] = struct{}{}
	}
	w.mu.Unlock()
}

func (p *audioPlace) recordRetries(page audioPage) bool {
	n := len(page.retryOwners)
	if n == 0 {
		return true
	}
	if n >= audioRetryPageMax || n != len(page.retryIDs) || n != len(page.retryAts) || n != len(page.retryWrittens) {
		return false
	}
	if p.retries == nil {
		p.retries = make(map[audioKey]audioRetry, n)
	}
	for i := range n {
		k := audioKey{uid: page.retryOwners[i], id: page.retryIDs[i]}
		existing, ok := p.retries[k]
		if !ok && len(p.retries) >= audioRetryCacheMax {
			return false
		}
		entry := audioRetry{uid: k.uid, id: k.id, at: page.retryAts[i], written: page.retryWrittens[i]}
		if ok && existing.written.Before(entry.written) {
			entry.written = existing.written
		}
		p.retries[k] = entry
	}
	return true
}

const retryStatusSQL = `SELECT s.uid,s.session_id,s.audio_retry_at
	FROM unnest($1::text[],$2::text[]) AS p(uid,session_id)
	JOIN sessions s USING (uid,session_id)
	WHERE s.deleted_at IS NULL AND s.audio_retry_at IS NOT NULL AND ` + storesAudio

func (p *audioPlace) dueRetries(now time.Time) []audioRetry {
	var due []audioRetry
	for _, r := range p.retries {
		if !r.at.After(now) && r.written.Before(p.from) {
			due = append(due, r)
		}
	}
	slices.SortFunc(due, func(a, b audioRetry) int {
		if c := a.written.Compare(b.written); c != 0 {
			return c
		}
		if c := cmp.Compare(a.uid, b.uid); c != 0 {
			return c
		}
		return cmp.Compare(a.id, b.id)
	})
	return due
}

func (p *audioPlace) markLeasedRetries(leased []AudioTarget, nextAt time.Time) map[audioKey]struct{} {
	leasedKeys := make(map[audioKey]struct{}, len(leased))
	for _, target := range leased {
		k := audioKey{uid: target.UID, id: target.ID}
		leasedKeys[k] = struct{}{}
		if nextAt.Before(p.expires) {
			entry := p.retries[k]
			entry.at = nextAt
			p.retries[k] = entry
		} else {
			delete(p.retries, k)
		}
	}
	return leasedKeys
}

func (p *audioPlace) reconcileUnleasedRetries(ctx context.Context, tx pgx.Tx, now time.Time, due []audioRetry, leasedKeys map[audioKey]struct{}) error {
	var remOwners, remIDs []string
	for _, r := range due {
		if _, ok := leasedKeys[audioKey{uid: r.uid, id: r.id}]; !ok {
			remOwners = append(remOwners, r.uid)
			remIDs = append(remIDs, r.id)
		}
	}
	if len(remOwners) == 0 {
		return nil
	}
	rows, err := tx.Query(ctx, retryStatusSQL, remOwners, remIDs)
	if err != nil {
		return err
	}
	defer rows.Close()
	stillPending := make(map[audioKey]time.Time, len(remOwners))
	for rows.Next() {
		var uid, id string
		var retryAt time.Time
		if scanErr := rows.Scan(&uid, &id, &retryAt); scanErr != nil {
			return scanErr
		}
		stillPending[audioKey{uid: uid, id: id}] = retryAt
	}
	if rowsErr := rows.Err(); rowsErr != nil {
		return rowsErr
	}
	for i := range remOwners {
		k := audioKey{uid: remOwners[i], id: remIDs[i]}
		retryAt, ok := stillPending[k]
		if !ok || !retryAt.Before(p.expires) {
			delete(p.retries, k)
			continue
		}
		if retryAt.After(now) {
			entry := p.retries[k]
			entry.at = retryAt
			p.retries[k] = entry
		}
	}
	return nil
}

func (p *audioPlace) claimDueRetries(ctx context.Context, tx pgx.Tx, now time.Time, limit int) ([]AudioTarget, error) {
	if len(p.retries) == 0 || limit <= 0 {
		return nil, nil
	}
	due := p.dueRetries(now)
	if len(due) == 0 {
		return nil, nil
	}
	owners := make([]string, len(due))
	ids := make([]string, len(due))
	for i, r := range due {
		owners[i], ids[i] = r.uid, r.id
	}
	leased, err := leaseAudio(ctx, tx, now, limit, claimAudioSQL, owners, ids)
	if err != nil {
		return nil, err
	}
	leasedKeys := p.markLeasedRetries(leased, now.Add(AudioRetry))
	if len(leased) == limit {
		return leased, nil
	}
	if err = p.reconcileUnleasedRetries(ctx, tx, now, due, leasedKeys); err != nil {
		return nil, err
	}
	return leased, nil
}
