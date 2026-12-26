package review

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reader supplies owner-scoped projections for the staged Review surface.
type Reader interface {
	ConversationEntities(context.Context, apix.Call, string) (EntityList, error)
	Projects(context.Context, apix.Call) ([]Entity, error)
	OpenLoops(context.Context, apix.Call, *time.Location) ([]Card, error)
}

// Entity is an entry in the project directory.
type Entity struct {
	ID   string `json:"entity_id"`
	Type string `json:"type"`
	Name string `json:"name"`
}

// Card is a pending open-loop question and its persisted answer date.
type Card struct {
	ID          string `json:"card_id"`
	Date        string `json:"date"`
	Question    string `json:"question"`
	ContextLine string `json:"context_line"`
}
