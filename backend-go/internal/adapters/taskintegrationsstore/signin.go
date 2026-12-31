package taskintegrationsstore

import (
	"context"
	"crypto/sha256"
	"fmt"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func marks(row directoryRow) []any {
	result := []any{"", ""}
	for i, k := range []string{"access_token", "refresh_token"} {
		if token, ok := row[k].(string); ok {
			result[i] = fmt.Sprintf("%x", sha256.Sum256([]byte(token)))
		}
	}
	return result
}

// Match database.users.own_credentials before either using or updating a sign-in.
func own(row directoryRow) directoryRow {
	stored, ok := row["credential_marks"].([]any)
	expected := marks(row)
	if row["credential_marks"] == nil || ok && len(stored) == 2 && stored[0] == expected[0] && stored[1] == expected[1] {
		return row
	}
	for _, k := range []string{"access_token", "refresh_token", "expires_at", "connection_id"} {
		delete(row, k)
	}
	row["connected"] = false
	return row
}

func (s Providers) connection(ctx context.Context, c apix.Call, key string) (directoryRow, error) {
	row, err := readTenant(ctx, c, s.Store.docs, func(o tenantReader) (directoryRow, error) { return o.get(integrations, key) })
	if err != nil {
		return nil, err
	}
	connected := pyvalue.WithBytes(row["connected"])
	data := own(row)
	if connected && data["connected"] == false {
		_, err = s.save(ctx, c, key, data, directoryRow{"connected": false})
	}
	return data, err
}

// Recheck the sign-in and all three credentials inside the same transaction as
// the narrow update. A parallel refresh of this sign-in can win the race.
func (s Providers) save(ctx context.Context, c apix.Call, key string, started, patch directoryRow) (directoryRow, error) {
	return fenced(ctx, c, s.Store.docs, func(o ownerTx) (directoryRow, error) {
		row, err := o.get(integrations, key)
		if err != nil {
			return nil, err
		}
		current := own(row)
		if len(current) == 0 || !sameCredential(current["connection_id"], started["connection_id"]) {
			return nil, nil
		}
		refused := patch["connected"] == false
		if current["connected"] == false && started["connected"] != false && (refused || !pyvalue.WithBytes(current["sign_in_refused"])) {
			return nil, nil
		}
		for _, k := range []string{"access_token", "refresh_token", "expires_at"} {
			if !sameCredential(current[k], started[k]) {
				return current, nil
			}
		}
		fields := maps.Clone(patch)
		fields["updated_at"] = s.Clock.Now().UTC().Truncate(time.Microsecond)
		fields["sign_in_refused"] = refused
		maps.Copy(current, fields)
		if pyvalue.WithBytes(current["connection_id"]) {
			fields["credential_marks"] = marks(current)
			current["credential_marks"] = fields["credential_marks"]
		}
		ref, err := o.doc(integrations, key)
		if err != nil {
			return nil, err
		}
		return current, o.tx.Update(ref, fields)
	})
}

func (s Providers) update(ctx context.Context, c apix.Call, key string, data, patch directoryRow) error {
	row, err := s.save(ctx, c, key, data, patch)
	if err != nil {
		return err
	}
	if row == nil {
		return directoryFailure(401, providerName(key)+" was reconnected or disconnected")
	}
	clear(data)
	maps.Copy(data, row)
	return nil
}

// Sign-in ids and tokens are strings. A missing legacy field compares equal to null.
func sameCredential(a, b any) bool {
	switch a.(type) {
	case nil, string, bool, time.Time, int64, float64:
		return a == b
	default:
		return false
	}
}
