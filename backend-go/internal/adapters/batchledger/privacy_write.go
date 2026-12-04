package batchledger

import (
	"context"
	"crypto/rand"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// PrivacyAuthority is the complete batch privacy decision cached by Python.
type PrivacyAuthority struct {
	Generation  int64
	Blocked     bool
	Purging     bool
	MemoBlocked bool
}

// WritePrivacyAuthority rotates the Python memo witness in the same transaction
// as the authority fields. An empty expected token is for the first publication.
func (l *Ledger) WritePrivacyAuthority(ctx context.Context, a queue.Admitting, expectedToken string, next PrivacyAuthority) (string, error) {
	if next.Generation < 0 || expectedToken != "" && !validMemoToken(expectedToken) {
		return "", ErrInput
	}
	ref, err := docstore.Doc(privacyCollection, ownerKey(a.Tenant()))
	if err != nil {
		return "", err
	}
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return "", err
	}
	token := hex.EncodeToString(nonce[:])
	fields := map[string]any{
		"memo_token": token, "memo_schema": 1, "generation": next.Generation,
		"blocked": next.Blocked, "purging": next.Purging, "memo_blocked": next.MemoBlocked,
	}
	err = l.admissionTxn(ctx, a, a.Tenant(), func(t transaction) error {
		var prior map[string]any
		t.counts.privacyReads++
		found, err := t.tx.Get(ref, &prior)
		if err != nil {
			return err
		}
		if !found && expectedToken == "" {
			t.counts.writes++
			return t.tx.Create(ref, fields)
		}
		previous, ok := prior["generation"].(int64)
		if expectedToken == "" || prior["memo_token"] != expectedToken || !ok || previous > next.Generation {
			return ErrConflict
		}
		t.counts.writes++
		return t.tx.Update(ref, fields)
	})
	if err != nil {
		return "", err
	}
	return token, nil
}
