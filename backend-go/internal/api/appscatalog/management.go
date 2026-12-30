package appscatalog

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const reasonManagedMalformed apix.Reason = "app_management_malformed"

var (
	// ErrAppMissing indicates a missing or unavailable marketplace version.
	ErrAppMissing = errors.New("app unavailable")
	// ErrAppMalformed indicates a stored app the handler cannot process.
	ErrAppMalformed = errors.New("malformed app record")
)

func managedError(err error) error {
	switch {
	case errors.Is(err, ErrAppMissing):
		return notFound()
	case errors.Is(err, ErrAppMalformed):
		return internalRefusal(reasonManagedMalformed)
	default:
		return err
	}
}
