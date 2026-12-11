package screenframes

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func issue(where, field, kind, message string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: kind, Loc: []any{where, field}, Msg: message})
}

func decodeJSON[T any](in apix.Input, strict bool) (T, *apix.Error) {
	var result *T
	d := json.NewDecoder(bytes.NewReader(in.Body))
	if strict {
		d.DisallowUnknownFields()
	}
	err := d.Decode(&result)
	var syntax *json.SyntaxError
	switch {
	case errors.As(err, &syntax):
		return *new(T), apix.BadJSON(syntax.Offset - 1)
	case errors.Is(err, io.ErrUnexpectedEOF):
		return *new(T), apix.BadJSON(int64(len(in.Body)))
	case err != nil || result == nil:
		return *new(T), issue("body", "", "value_error", "Invalid request body")
	}
	if err := d.Decode(new(any)); !errors.Is(err, io.EOF) {
		return *new(T), apix.BadJSON(d.InputOffset())
	}
	return *result, nil
}

func query(in apix.Input, name string) string {
	values := in.Query(name)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

func queryInt(in apix.Input, key string, fallback, lower, upper int64, required bool) (int64, *apix.Error) {
	if len(in.Query(key)) == 0 && !required {
		return fallback, nil
	}
	if len(in.Query(key)) == 0 {
		return 0, issue("query", key, "missing", "Field required")
	}
	n, err := strconv.ParseInt(strings.TrimSpace(query(in, key)), 10, 64)
	switch {
	case err != nil:
		return 0, issue("query", key, "int_parsing", "Input should be a valid integer")
	case n < lower:
		return 0, issue("query", key, "greater_than_equal", "Input is below minimum")
	case n > upper:
		return 0, issue("query", key, "less_than_equal", "Input exceeds maximum")
	}
	return n, nil
}

func pathID(in apix.Input, key string) (string, *apix.Error) {
	v := in.Path(key)
	if !Opaque(v) || len(v) > 1500 {
		return "", issue("path", key, "value_error", "Invalid identifier")
	}
	return v, nil
}

func conversationID(in apix.Input) (string, *apix.Error) {
	return pathID(in, "conversation_id")
}

func requestID(in apix.Input) (string, *apix.Error) { return pathID(in, "request_id") }

func textLength(s string, minLen, maxLen int) bool {
	n := utf8.RuneCountInString(s)
	return minLen <= n && n <= maxLen
}

func validDevice(d Device) *apix.Error {
	if !textLength(d.ID, 1, 256) {
		return issue("body", "device_id", "value_error", "Invalid device_id")
	}
	if d.Generation < 0 {
		return issue("body", "account_generation", "greater_than_equal", "Input is below minimum")
	}
	return nil
}

func optional(v *string, limit int) bool {
	return v == nil || textLength(*v, 0, limit)
}

func trim(v *string) *string {
	if v != nil {
		value := strings.TrimSpace(*v)
		if value != "" {
			return &value
		}
	}
	return nil
}
