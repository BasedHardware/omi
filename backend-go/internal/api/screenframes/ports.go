// Package screenframes serves screen activity and previously approved frame evidence.
package screenframes

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ActivityStore owns the screen activity documents.
type ActivityStore interface {
	WriteActivity(context.Context, apix.Call, map[string]ActivityRow) error
	ListActivity(context.Context, apix.Call, ActivityQuery) ([]ActivityRow, error)
}

// SyncEffects handles entitlement-aware vector writes and keyframe reconciliation.
type SyncEffects interface {
	WriteVectors(context.Context, apix.Call, []SyncRow) error
	ReconcileKeyframes(context.Context, apix.Call, Device, int64) error
}

// RequestStore owns the owner- and generation-fenced frame request state machine.
type RequestStore interface {
	Create(context.Context, apix.Call, CreateRequest) (Envelope, error)
	Status(context.Context, apix.Call, string, int64) (FrameRequest, error)
	Pending(context.Context, apix.Call, Device, int, bool) ([]FrameRequest, error)
	Transition(context.Context, apix.Call, string, StateUpdate) (FrameRequest, error)
	ReserveUpload(context.Context, apix.Call, string, Device, string, int) error
	CommitUpload(context.Context, apix.Call, string, Device, string, int) (FrameRequest, error)
}

// PromotionStore owns the reference transfer between temporary uploads and photos.
type PromotionStore interface {
	ReservePromotion(context.Context, apix.Call, string, Promotion) (FrameRequest, error)
	Attach(context.Context, apix.Call, string, Promotion, string) (FrameRequest, error)
	AcknowledgeCleanup(context.Context, apix.Call, string) error
	Photo(context.Context, apix.Call, string, string) (string, string, error)
	Generation(context.Context, apix.Call, int64) error
}

// ScreenshotStore owns settings and the metadata of approved screenshots.
type ScreenshotStore interface {
	Settings(context.Context, apix.Call, *bool) (bool, error)
	FrameSet(context.Context, apix.Call, string, string, bool) (StoredSet, error)
	SharedSet(context.Context, apix.Call, string, string) (StoredSet, error)
	SetSharing(context.Context, apix.Call, string, bool) error
	DeleteFrames(context.Context, apix.Call, string, string, string) ([]Object, StoredSet, error)
	CompleteFrameDeletion(context.Context, apix.Call, string, Object) error
}

// Object identifies storage by owner and an opaque key. Conversation is set for screenshots.
type Object struct {
	Owner, Conversation, Key string
}

// SignedPair carries the URLs and their actual expiries.
type SignedPair struct {
	Content, Thumbnail               string
	ContentExpires, ThumbnailExpires time.Time
}

// Objects is the private object store and signer. Put and Copy must be create-only and
// retry-safe. Delete removes both variants for screenshots and succeeds for absent objects.
type Objects interface {
	Put(context.Context, apix.Call, Object, []byte) error
	Copy(context.Context, apix.Call, Object, Object) error
	Read(context.Context, apix.Call, Object) ([]byte, error)
	Delete(context.Context, apix.Call, Object) error
	Sign(context.Context, apix.Call, Object) (SignedPair, error)
}

// Ports are the unit's runtime dependencies. Missing optional effects fail closed.
type Ports struct {
	Activity    ActivityStore
	SyncEffects SyncEffects
	Requests    RequestStore
	Promotions  PromotionStore
	Screenshots ScreenshotStore
	Objects     Objects
	Bucket      string
	NewID       func() string
}
