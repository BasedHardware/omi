package updates

import (
	"bytes"
	"encoding/json"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type controlRequest struct {
	fields object

	enabled  bool
	expected *int64
}

func controlBody(path string, header ...apix.Issue) func(apix.Input) (controlRequest, *apix.Error) {
	return func(in apix.Input) (controlRequest, *apix.Error) {
		var req controlRequest
		fields, err := publisherBody(in, header...)
		if err != nil {
			return req, err
		}
		req.fields = fields
		var issues []apix.Issue
		body := bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})
		switch path {
		case incidentPath:
			issues = req.incident(body)
		case stablePath:
			issues = req.stable(body)
		case admissionPath:
			v, present := fields["promotion_enabled"]
			if !present {
				issues = append(issues, missingPublisherField(fields, "promotion_enabled"))
			} else if b, ok := v.(bool); ok {
				req.enabled = b
			} else {
				issues = append(issues, apix.Issue{Type: "bool_type", Loc: []any{"body", "promotion_enabled"}, Msg: "Input should be a valid boolean", Input: v})
			}
			issues = append(issues, extraFields(body, fields, "promotion_enabled")...)
		}
		if len(header)+len(issues) > 0 {
			return req, apix.Invalid(append(header, issues...)...)
		}
		return req, nil
	}
}

func extraFields(body []byte, fields object, keys ...string) []apix.Issue {
	var issues []apix.Issue
	dec := json.NewDecoder(bytes.NewReader(body))
	if _, err := dec.Token(); err != nil {
		return issues
	}
	seen := map[string]bool{}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil || dec.Decode(new(json.RawMessage)) != nil {
			break
		}
		name, ok := tok.(string)
		if ok && !slices.Contains(keys, name) && !seen[name] {
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", name}, Msg: "Extra inputs are not permitted", Input: fields[name]})
			seen[name] = true
		}
	}
	return issues
}
