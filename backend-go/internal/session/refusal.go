package session

import (
	"errors"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Both errors are a queue.ErrErased, so a caller that does not single them out refuses as before.
var (
	// ErrPrivacyPending refuses an upload that a cleanup still running stands in the way of.
	// The same upload can get another answer later.
	ErrPrivacyPending = fmt.Errorf("session: privacy cleanup is not settled: %w", queue.ErrErased)
	// ErrOwnerRefused refuses an upload because of its owner's own privacy state.
	ErrOwnerRefused = fmt.Errorf("session: owner refused: %w", queue.ErrErased)
)

// PrivacyRefusal names a refused upload's reason. A final reason wins over one that can lift.
func PrivacyRefusal(owner, final bool) error {
	switch {
	case final:
		return queue.ErrErased
	case owner:
		return ErrOwnerRefused
	default:
		return ErrPrivacyPending
	}
}

// ErrCapturePending keeps the original with its current custodian. It is
// never a terminal deletion receipt, even for a partially overlapping file.
var ErrCapturePending = errors.New("session: capture deletion pending")
