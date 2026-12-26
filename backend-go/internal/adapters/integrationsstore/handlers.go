package integrationsstore

import (
	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type unit struct {
	store    *Store
	plans    Plans
	channels ChannelConfig
}

// Bind supplies typed read handlers to the HTTP unit.
func Bind(store *Store, plans Plans, channels ChannelConfig) integrationapi.Handlers {
	u := unit{store: store, plans: plans, channels: channels}
	return integrationapi.Handlers{
		Status:     apix.Typed(pathValue("app_key"), store.status, body),
		Onboarding: apix.Typed(empty, store.onboarding, body),
		XStatus:    apix.Typed(empty, store.xStatus, body),
		Posts:      apix.Typed(decodePosts, store.posts, body),
		Meeting:    apix.Typed(pathValue("meeting_id"), store.meeting, body),
		Meetings:   apix.Typed(decodeMeetings, store.meetings, body),
		Links:      apix.Typed(empty, u.links, body),
		Jobs:       apix.Typed(decodeJobs, store.jobs, body),
		Job:        apix.Typed(pathValue("job_id"), store.job, body),
	}
}

func body[T any](value T) apix.Output { return apix.Output{Body: value} }

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func pathValue(name string) func(apix.Input) (string, *apix.Error) {
	return func(in apix.Input) (string, *apix.Error) { return in.Path(name), nil }
}
