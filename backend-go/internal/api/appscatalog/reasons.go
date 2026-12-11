package appscatalog

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The statuses the unit answers with. A family may not import net/http.
const (
	statusForbidden = 403
	statusNotFound  = 404
	statusInternal  = 500
)

// The reasons this unit emits besides the shell's own. A reason is the closed label of a
// response for metrics and logs; it is never on the wire.
const (
	ReasonAppNotFound         apix.Reason = "app_not_found"
	ReasonAppForbidden        apix.Reason = "app_forbidden"
	ReasonCacheUnavailable    apix.Reason = "catalog_cache_unavailable"
	ReasonCountersUnavailable apix.Reason = "counters_unavailable"
	ReasonUsageUncounted      apix.Reason = "usage_uncounted"
	ReasonReviewMalformed     apix.Reason = "review_malformed"
)

// Reasons lists every reason the unit declares, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonAppNotFound, ReasonAppForbidden, ReasonCacheUnavailable, ReasonCountersUnavailable,
		ReasonUsageUncounted, ReasonReviewMalformed,
	}
}

const internalDetail = "Internal Server Error"

func refusal(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

func notFound() *apix.Error { return refusal(statusNotFound, ReasonAppNotFound, "App not found") }

// refused turns a port's refusal into the response Python gives in that state: an
// unhandled Redis failure there is a 500. Any other error is returned unchanged for the
// shell to map (an owner being deleted, a store fault).
func refused(err error) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, ErrCacheUnavailable):
		return refusal(statusInternal, ReasonCacheUnavailable, internalDetail)
	case errors.Is(err, ErrSignalsUnavailable):
		return refusal(statusInternal, ReasonCountersUnavailable, internalDetail)
	case errors.Is(err, ErrUsageUncounted):
		return refusal(statusInternal, ReasonUsageUncounted, internalDetail)
	default:
		return err
	}
}
