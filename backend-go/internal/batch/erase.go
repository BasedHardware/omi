package batch

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Scopes select the batch records affected by an authorized erase.
const (
	EraseAccount      = "account"
	EraseConversation = "conversation"
	EraseProtection   = "protection"
	EraseOwnerCancel  = "owner_cancel"

	erasePageSize = 64
	// GPUUploadGrace is D5's extra allowance beyond the maximum GPU lease.
	GPUUploadGrace = 10 * time.Minute
)

// Erasure errors carry bounded causes and no tenant data.
var (
	ErrEraseScope     = errors.New("batch: invalid erase scope")
	ErrEraseAuthority = errors.New("batch: erase intent not authorized")
	ErrEraseInventory = errors.New("batch: invalid erase inventory")
	ErrEraseUnwired   = errors.New("batch: erasure dependencies unavailable")
)

// ValidateEraseScope checks shape only. Live erases also require an authoritative intent.
func ValidateEraseScope(scope EraseScope) error {
	if !eraseID(scope.Owner.ID) || scope.PrivacyGeneration < 0 {
		return ErrEraseScope
	}
	switch scope.Kind {
	case EraseAccount:
		if scope.Owner.Epoch == 0 && scope.PrivacyGeneration == 0 && scope.ConversationID == "" && scope.UploadID == "" {
			return nil
		}
	case EraseConversation:
		if scope.Owner.Epoch > 0 && eraseID(scope.ConversationID) && scope.UploadID == "" {
			return nil
		}
	case EraseProtection:
		if scope.Owner.Epoch > 0 && scope.PrivacyGeneration > 0 && scope.ConversationID == "" && scope.UploadID == "" {
			return nil
		}
	case EraseOwnerCancel:
		if scope.Owner.Epoch > 0 && eraseID(scope.UploadID) && scope.ConversationID == "" {
			return nil
		}
	}
	return ErrEraseScope
}

func eraseID(id string) bool {
	return len(id) > 0 && len(id) <= 256 && id != "." && id != ".." &&
		strings.TrimSpace(id) == id && !strings.ContainsAny(id, "/\\\x00\r\n")
}

// EraseFence is the durable result of closing a scope. DrainFrom is the
// database time when an external writer was fenced. It is zero if none needs
// to drain. A retry returns the original instant and maximum lease.
type EraseFence struct {
	DrainFrom   time.Time
	MaxGPULease time.Duration
}

// ErasePendingError tells the caller to retry at or after the durable fence deadline.
type ErasePendingError struct {
	RetryAfter time.Duration
}

func (*ErasePendingError) Error() string { return "batch: erase waiting for external writers" }

// ErasePage is one keyset page from the fenced inventory. Prefixes cover
// unregistered objects and must be exclusive to the exact erase scope.
type ErasePage struct {
	Artifacts []Artifact
	Prefixes  []string
	Next      string
}

// EraseBackend is the K5 erasure seam. Scope membership uses frozen target,
// source and alias dependencies for conversations, and generations strictly
// below the authority generation for protection. Account erasure spans epochs.
type EraseBackend interface {
	// Fence waits for affected local guards and durably closes admission,
	// claims, renewals, settles and successor creation without removing rows.
	// Cancellation checks that its upload is detached before closing it.
	Fence(ctx context.Context, a queue.Admitting, scope EraseScope) (EraseFence, error)
	Inventory(ctx context.Context, a queue.Admitting, scope EraseScope, after string, limit int) (ErasePage, error)
	// JobKeys includes affected successor keys even if they were never inserted.
	JobKeys(ctx context.Context, a queue.Admitting, scope EraseScope, after string, limit int) ([]string, error)
	// RemoveRows clears the frozen members. A conversation may retain only
	// ordering edges. Protection does not remove the owner pin.
	RemoveRows(ctx context.Context, a queue.Admitting, scope EraseScope) error
}

// EraseJournal records the authorized intent durably outside the restored
// database before any destructive step. Lost acknowledgments may repeat it.
type EraseJournal interface {
	RecordErase(ctx context.Context, a queue.Admitting, scope EraseScope) error
}

// EraseObjects adds bounded, generation-specific prefix cleanup for crash orphans.
type EraseObjects interface {
	DeleteErased(ctx context.Context, a queue.Admitting, artifact Artifact) error
	DeletePrefix(ctx context.Context, a queue.Admitting, scope EraseScope, uri string) error
}

// Eraser coordinates authority, the durable fence, object inventory and row removal.
type Eraser struct {
	Queue   *queue.Store
	Backend EraseBackend
	Objects EraseObjects
	Clock   Clock
}

// Erase verifies live authority and records the intent before beginning erasure.
func (e Eraser) Erase(ctx context.Context, scope EraseScope, authority EraseAuthority, journal EraseJournal) error {
	if authority == nil || journal == nil {
		return ErrEraseAuthority
	}
	return e.erase(ctx, scope, authority, journal)
}

// ReplayErase reapplies an intent from a trusted, independent restore journal.
// Operators keep admission and workers closed throughout the replay.
func (e Eraser) ReplayErase(ctx context.Context, scope EraseScope) error {
	return e.erase(ctx, scope, nil, nil)
}

func (e Eraser) erase(ctx context.Context, scope EraseScope, authority EraseAuthority, journal EraseJournal) error {
	if err := ValidateEraseScope(scope); err != nil {
		return err
	}
	if e.Queue == nil || e.Backend == nil || e.Objects == nil {
		return ErrEraseUnwired
	}
	enter := false
	err := e.Queue.Tenant(ctx, scope.Owner.ID, func(sc *queue.Scope) error {
		enter = true
		return sc.Subject(ctx, "batch-erase", scope.Owner.ID, func() error {
			a := sc.Admitting()
			if authority != nil {
				if err := authority.CheckErase(ctx, a, scope); err != nil {
					return err
				}
				if err := journal.RecordErase(ctx, a, scope); err != nil {
					return err
				}
			}
			return e.eraseFenced(ctx, sc, scope)
		})
	})
	if !enter && errors.Is(err, queue.ErrErased) {
		return nil
	}
	if err == nil && scope.Kind == EraseAccount {
		return e.Queue.EraseQueue(ctx, scope.Owner.ID)
	}
	return err
}

func (e Eraser) eraseFenced(ctx context.Context, sc *queue.Scope, scope EraseScope) error {
	a := sc.Admitting()
	fence, err := e.Backend.Fence(ctx, a, scope)
	if err != nil {
		return err
	}
	if !fence.DrainFrom.IsZero() {
		if e.Clock == nil || fence.MaxGPULease <= 0 {
			return ErrEraseUnwired
		}
		now, err := e.Clock.AdmissionNow(ctx, a)
		if err != nil {
			return err
		}
		readyAt := fence.DrainFrom.Add(fence.MaxGPULease).Add(GPUUploadGrace)
		if now.Before(readyAt) {
			return &ErasePendingError{RetryAfter: readyAt.Sub(now)}
		}
	}
	if err := e.eraseObjects(ctx, a, scope); err != nil {
		return err
	}
	if err := e.eraseJobs(ctx, sc, scope); err != nil {
		return err
	}
	return e.Backend.RemoveRows(ctx, a, scope)
}

func (e Eraser) eraseObjects(ctx context.Context, a queue.Admitting, scope EraseScope) error {
	cursor := ""
	for {
		page, err := e.Backend.Inventory(ctx, a, scope, cursor, erasePageSize)
		if err != nil {
			return err
		}
		if len(page.Artifacts)+len(page.Prefixes) > erasePageSize || page.Next != "" && page.Next <= cursor {
			return ErrEraseInventory
		}
		if err := e.deleteObjectPage(ctx, a, scope, page); err != nil {
			return err
		}
		if page.Next == "" {
			return nil
		}
		cursor = page.Next
	}
}

func (e Eraser) deleteObjectPage(ctx context.Context, a queue.Admitting, scope EraseScope, page ErasePage) error {
	for _, artifact := range page.Artifacts {
		if !scopeContainsArtifact(scope, artifact) {
			return ErrEraseInventory
		}
		if err := e.Objects.DeleteErased(ctx, a, artifact); err != nil {
			return err
		}
	}
	for _, prefix := range page.Prefixes {
		if err := e.Objects.DeletePrefix(ctx, a, scope, prefix); err != nil {
			return err
		}
	}
	return nil
}

func scopeContainsArtifact(scope EraseScope, artifact Artifact) bool {
	if scope.Owner.ID != artifact.Key.OwnerID || artifact.PrivacyGeneration < 0 {
		return false
	}
	switch scope.Kind {
	case EraseAccount:
		return true
	case EraseProtection:
		return artifact.PrivacyGeneration < scope.PrivacyGeneration
	case EraseConversation:
		return artifact.PrivacyGeneration <= scope.PrivacyGeneration
	case EraseOwnerCancel:
		return scope.Owner.Epoch == artifact.Key.Epoch && artifact.PrivacyGeneration <= scope.PrivacyGeneration
	}
	return false
}

func (e Eraser) eraseJobs(ctx context.Context, sc *queue.Scope, scope EraseScope) error {
	a := sc.Admitting()
	cursor := ""
	for {
		keys, err := e.Backend.JobKeys(ctx, a, scope, cursor, erasePageSize)
		if err != nil {
			return err
		}
		if len(keys) > erasePageSize {
			return ErrEraseInventory
		}
		for _, key := range keys {
			if key <= cursor || !eraseBatchKey(scope.Owner.ID, key) {
				return ErrEraseInventory
			}
			if err := sc.EraseJob(ctx, key); err != nil {
				return err
			}
			cursor = key
		}
		if len(keys) < erasePageSize {
			return nil
		}
	}
}

// Reject a foreign owner's or another queue family's job even if an inventory
// adapter returned it by mistake.
func eraseBatchKey(owner, key string) bool {
	kind, rest, found := strings.Cut(key, ":")
	if !found || !strings.HasPrefix(rest, fmt.Sprintf("%d:%s:", len(owner), owner)) {
		return false
	}
	switch kind {
	case "bc", "bp", "bk", "bj", "bu":
		return true
	}
	return false
}
