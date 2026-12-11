package httpunit

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

func decodeMutation(contract taskintegrations.Contract) func(apix.Input) (taskintegrationsstore.Mutation, *apix.Error) {
	return func(in apix.Input) (taskintegrationsstore.Mutation, *apix.Error) {
		var input any
		if len(in.Body) != 0 {
			var rejection *apix.Error
			input, rejection = rawBody(in.Body)
			if rejection != nil {
				return taskintegrationsstore.Mutation{}, rejection
			}
		}
		key, generation, issues := mutationHeaders(in)
		if input == nil {
			issues = append(issues, issue("missing", "body", "", "Field required", nil))
			return taskintegrationsstore.Mutation{}, apix.Invalid(issues...)
		}
		doc, invalid := taskintegrations.Validate(contract, input)
		for _, item := range invalid {
			issues = append(issues, apix.Issue{Type: item.Type, Loc: append([]any{"body"}, item.Path...), Msg: item.Message, Input: item.Input})
		}
		if len(issues) != 0 {
			return taskintegrationsstore.Mutation{}, apix.Invalid(issues...)
		}
		return taskintegrationsstore.Mutation{Body: doc, Key: key, Generation: generation}, nil
	}
}

func rawBody(data []byte) (any, *apix.Error) {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return nil, apix.BadJSON(syntax.Offset - 1)
		}
		return nil, apix.BadJSON(int64(len(data)))
	}
	end := decoder.InputOffset()
	if err := decoder.Decode(new(any)); !errors.Is(err, io.EOF) {
		return nil, apix.BadJSON(end + int64(len(data[end:])-len(bytes.TrimLeft(data[end:], " \t\r\n"))))
	}
	return value, nil
}

func mutationHeaders(in apix.Input) (string, int64, []apix.Issue) {
	var issues []apix.Issue
	keyValues := in.HeaderValues(idempotencyHeader)
	key := headerText(in.Header(idempotencyHeader))
	switch {
	case len(keyValues) == 0:
		issues = append(issues, issue("missing", "header", idempotencyHeader, "Field required", nil))
	case key == "":
		issues = append(issues, issue("string_too_short", "header", idempotencyHeader, "String should have at least 1 character", key))
	case utf8.RuneCountInString(key) > 512:
		issues = append(issues, issue("string_too_long", "header", idempotencyHeader, "String should have at most 512 characters", key))
	}
	raw := in.Header(generationHeader)
	generation, err := parseGeneration(raw)
	switch {
	case len(in.HeaderValues(generationHeader)) == 0:
		issues = append(issues, issue("missing", "header", generationHeader, "Field required", nil))
	case err != nil:
		issues = append(issues, issue("int_parsing", "header", generationHeader, "Input should be a valid integer, unable to parse string as an integer", raw))
	case generation < 0:
		issues = append(issues, issue("greater_than_equal", "header", generationHeader, "Input should be greater than or equal to 0", raw))
	}
	return key, generation, issues
}

// ASGI decodes HTTP header values as Latin-1 before Pydantic validates them.
func headerText(raw string) string {
	var text strings.Builder
	text.Grow(len(raw))
	for i := range len(raw) {
		text.WriteRune(rune(raw[i]))
	}
	return text.String()
}

func parseGeneration(raw string) (int64, error) {
	// Pydantic accepts integer strings such as "3.0" as well as "3".
	number := strings.TrimSpace(raw)
	if integer, fractional, found := strings.Cut(number, "."); found && fractional != "" && strings.Trim(fractional, "0") == "" {
		number = integer
	}
	return strconv.ParseInt(number, 10, 64)
}

func issue(kind, source, name, message string, value any) apix.Issue {
	loc := []any{source}
	if name != "" {
		loc = append(loc, name)
	}
	return apix.Issue{Type: kind, Loc: loc, Msg: message, Input: value}
}

func (s service) decodeDebug(in apix.Input) (taskintegrationsstore.DebugRequest, *apix.Error) {
	var issues []apix.Issue
	var enabled bool
	if values := in.HeaderValues(debugHeader); len(values) != 0 {
		var ok bool
		enabled, ok = taskintegrations.Bool(values[0])
		if !ok {
			issues = append(issues, issue("bool_parsing", "header", debugHeader, "Input should be a valid boolean, unable to interpret input", values[0]))
		}
	}
	var device *string
	if values := in.Query("device_id"); len(values) != 0 {
		raw := values[len(values)-1]
		device = &raw
		switch n := utf8.RuneCountInString(raw); {
		case n == 0:
			issues = append(issues, issue("string_too_short", "query", "device_id", "String should have at least 1 character", raw))
		case n > 128:
			issues = append(issues, issue("string_too_long", "query", "device_id", "String should have at most 128 characters", raw))
		}
	}
	if len(issues) != 0 {
		return taskintegrationsstore.DebugRequest{}, apix.Invalid(issues...)
	}
	scope, err := s.bindDevice(in, device, false)
	return taskintegrationsstore.DebugRequest{EvaluationID: in.Path("evaluation_id"), Enabled: enabled, Device: scope, BindingError: err}, nil
}

func (s service) decodeSnapshot(kind taskintegrations.Contract) func(apix.Input) (taskintegrationsstore.SnapshotRequest, *apix.Error) {
	decode := decodeMutation(kind)
	return func(in apix.Input) (taskintegrationsstore.SnapshotRequest, *apix.Error) {
		input, refused := decode(in)
		if refused != nil {
			return taskintegrationsstore.SnapshotRequest{}, refused
		}
		requested := taskintegrations.String(input.Body, "device_id")
		id, err := s.bindDevice(in, &requested, true)
		input.Body["device_id"] = id
		return taskintegrationsstore.SnapshotRequest{Mutation: input, Kind: kind, BindingError: err}, nil
	}
}

func (s service) bindDevice(in apix.Input, requested *string, required bool) (string, error) {
	if s.devices == nil {
		return "", taskintegrationsstore.ErrPeerUnavailable
	}
	hash := in.Header(deviceHeader)
	resolved := s.devices(in.Header(platformHeader), hash)
	if resolved == "" && (required || requested != nil) {
		return "", taskintegrationsstore.ErrDeviceMissing
	}
	if requested != nil && *requested != resolved && *requested != strings.ToLower(strings.TrimSpace(hash)) {
		return "", taskintegrationsstore.ErrDeviceMismatch
	}
	return resolved, nil
}
