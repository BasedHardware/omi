package conversations

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func rowRevision(ref Ref, row map[string]any) (Revision, error) {
	if _, folded := row[finalization.FoldedCustodyField]; folded {
		// Coordination CAS is checked separately by the owner-bound
		// lifecycle transaction. Its lease and receipts can change while
		// the same transcript, corrections and user fields are in flight.
		row = maps.Clone(row)
		delete(row, finalization.FoldedCustodyField)
	}
	raw, err := json.Marshal(revisionValue(row))
	if err != nil {
		return Revision{}, ErrUndecodable
	}
	return Revision{ref: ref, digest: sha256.Sum256(raw)}, nil
}

// Firestore distinguishes bytes from strings, and doubles from integers. Preserve those
// distinctions in the comparison token and allow Firestore's non-finite double values.
func revisionValue(value any) any {
	switch value := value.(type) {
	case map[string]any:
		fields := make(map[string]any, len(value))
		for key, child := range value {
			fields[key] = revisionValue(child)
		}
		return fields
	case []any:
		items := make([]any, len(value))
		for i, child := range value {
			items[i] = revisionValue(child)
		}
		return []any{"array", items}
	case float64:
		return []any{"double", math.Float64bits(value)}
	default:
		return []any{fmt.Sprintf("%T", value), value}
	}
}
