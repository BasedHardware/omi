package speakerstore

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Pin updates the person and bumps the People generation in the same fenced transaction.
func (s *Store) Pin(ctx context.Context, call apix.Call, now time.Time, id string, pinned bool) (map[string]any, error) {
	owner := call.Tenant()
	person, err := docstore.Doc("users", owner, "people", id)
	if err != nil {
		return nil, err
	}
	generation, err := docstore.Doc("users", owner, "people_meta", "generation")
	if err != nil {
		return nil, err
	}
	var row fields
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var read fields
		exists, readErr := tx.Get(person, &read)
		if readErr != nil {
			return readErr
		}
		if !exists {
			return speakers.ErrPersonMissing
		}
		row = read
		if truthy(row["pinned"]) == pinned {
			return nil
		}
		row["pinned"], row["pinned_at"], row["updated_at"] = pinned, nil, now
		if pinned {
			row["pinned_at"] = now
		}
		update := fields{"pinned": pinned, "pinned_at": row["pinned_at"], "updated_at": now, "revision": nextRevision(row)}
		if writeErr := tx.Update(person, update); writeErr != nil {
			return writeErr
		}
		return tx.IncrementCounters(generation, fields{"generation": int64(1)})
	})
	if err != nil {
		return nil, err
	}
	return projectPerson(row, id)
}

func nextRevision(row fields) any {
	value, exists := row["revision"]
	switch revision := value.(type) {
	case int64:
		if revision == math.MaxInt64 {
			return revision
		}
		return revision + 1
	case float64:
		return revision + 1
	default:
		if !exists {
			return int64(2)
		}
		return int64(1)
	}
}
