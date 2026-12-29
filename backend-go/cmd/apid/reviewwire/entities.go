// Package reviewwire binds Review to the shared conversation read model.
package reviewwire

import (
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Reader uses product visibility for entity chips. The detail and Home routes
// have different inclusion rules for discarded conversations and holds.
func Reader(docs *docstore.Store, clk clock.Clock, secret string, limit int, duration time.Duration) *reviewstore.Store {
	codec := crypt.New(secret)
	zones := rowfacts.NewZoneCache(10000)
	store := reviewstore.New(docs, clk, secret, nil)
	store.DecodeMemory = memorystore.DecodeStoredMemory
	store.CardVisible = func(row map[string]any, presentation bool) (bool, error) {
		return rowvisible.Visible(row, readmodel.Visibility{Presentation: presentation, Now: clk.Now()})
	}
	return store.WithConversation(limit, duration, func(tx docstore.TenantReadTx, owner, id string, raw map[string]any, remaining int, deadline time.Time, parts func(map[string]any) ([]any, error)) (map[string]any, int, error) {
		b := &readmodel.Budget{MaxDocuments: remaining, ReadDeadline: deadline}
		facts := rowfacts.New(tx, owner, codec, clk, zones, b)
		facts.SuggestableVoices = voicefacts.New(tx, owner, codec, clk, b)
		reveal := func(v any, compressed bool) (any, error) { return storedcodec.RevealJSON(codec, owner, v, compressed) }
		transcript := storedcodec.Transcript(codec, owner, raw, parts)
		now := clk.Now()
		row, ok, err := rowprep.Prepare(readmodel.Stored{ID: id, Fields: raw}, transcript, owner, codec, reveal, facts, now)
		if errors.Is(err, readmodel.ErrBudgetExhausted) {
			return nil, 0, reviewstore.ErrEntityBudget
		}
		if err == nil && ok {
			ok, err = rowvisible.Visible(row, readmodel.Visibility{Now: now})
		}
		if err != nil {
			return nil, 0, review.MalformedProjection()
		}
		if !ok {
			return nil, b.Charged, nil
		}
		return row, b.Charged, nil
	})
}

// Changes binds the journal and the owner capture reader to the same tenant store.
func Changes(docs *docstore.Store, clk clock.Clock, secret string) *reviewstore.ChangesStore {
	return reviewstore.NewChanges(docs, clk, secret, reviewstore.DreamAudience{}, conversationviews.New(docs, crypt.New(secret)))
}
