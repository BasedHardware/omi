package convwrite

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrWaitOff preserves the unknown-route response for owners outside fast_end_feedback.
var ErrWaitOff = errors.New("wait disabled")

type waitRequest struct{ id, until string }
type waitResponse struct {
	state string
	body  json.RawMessage
}

func wait(r Reader) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (waitRequest, *apix.Error) {
		q := waitRequest{id: in.Path("conversation_id"), until: "summary"}
		if raw, missing := apix.QueryString(in, "until"); missing == nil {
			const choices = "'outline' or 'summary'"
			if raw != "outline" && raw != "summary" {
				return q, apix.Invalid(apix.Issue{Type: "literal_error", Msg: "Input should be " + choices, Loc: []any{"query", "until"}, Input: raw, Context: map[string]any{"expected": choices}})
			}
			q.until = raw
		}
		return q, nil
	}, func(ctx context.Context, c apix.Call, q waitRequest) (waitResponse, error) {
		state, body, err := r.Wait(ctx, c, q.id, q.until)
		if errors.Is(err, ErrWaitOff) {
			return waitResponse{}, &apix.Error{Status: 404, Reason: "summary_wait_off", Detail: "Not Found"}
		}
		if err != nil {
			return waitResponse{}, editError(err)
		}
		return waitResponse{state, body}, nil
	}, func(out waitResponse) apix.Output {
		return apix.Output{Body: out.body, Header: map[string]string{"X-Omi-Summary-Wait": out.state}}
	})
}
