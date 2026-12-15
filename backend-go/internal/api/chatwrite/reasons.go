package chatwrite

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

const refused apix.Reason = "chat_refused"

// Reasons lists the bounded domain labels.
func Reasons() []apix.Reason { return []apix.Reason{refused} }

func fail(status int, detail any) (apix.Output, error) {
	return apix.Output{}, &apix.Error{Status: status, Detail: detail, Reason: refused}
}

func invalid(kind string, fields ...any) *apix.Error {
	return apix.Invalid(apix.Issue{Type: kind, Loc: append([]any{"body"}, fields...), Msg: "Invalid request field"})
}
