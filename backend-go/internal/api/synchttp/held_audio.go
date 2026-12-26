package synchttp

import (
	"context"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// HeldAudio serves a single verified recording without releasing the hold.
func HeldAudio(stage string, read func(context.Context, apix.Call, string) ([]byte, error)) apix.Unit {
	r := apix.Route{Method: "GET", Pattern: HeldPath + "/{segment_id}/audio", Policy: heldPolicy()}
	if read != nil {
		r.Handle = apix.Typed(func(in apix.Input) (string, *apix.Error) { return in.Path("segment_id"), nil }, func(ctx context.Context, c apix.Call, id string) (output, error) {
			if stage != "dev" && stage != "prod" {
				return detail(503, "held_replay_stage_unavailable"), nil
			}
			missing := detail(404, "held_unit_not_found")
			if id == "" || strings.Contains(id, "/") || utf8.RuneCountInString(id) > 128 {
				return missing, nil
			}
			wav, err := read(ctx, c, id)
			if err != nil {
				return internalFailure()
			}
			if wav == nil {
				return missing, nil
			}
			return output{Status: 200, Raw: wav, Header: headers{"Content-Type": "audio/wav"}, Reason: "sync_response"}, nil
		}, func(o output) output { return o })
	}
	return apix.Unit{Name: "synchttp-held-audio", Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{r}}
}
