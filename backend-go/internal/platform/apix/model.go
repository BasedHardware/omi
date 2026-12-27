package apix

import (
	"bytes"
	"encoding/json"
	"strings"
)

func jsonMediaType(contentType string) bool {
	media, _, _ := strings.Cut(contentType, ";")
	main, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
	return main == "application" && (sub == "json" || strings.HasSuffix(sub, "+json"))
}

// ModelObject decodes a required FastAPI object after admission. The route
// must declare JSONBody and expose Content-Type. Other media arrive as bytes.
func ModelObject(in Input) (map[string]any, error) {
	var raw any
	if len(in.Body) > 0 {
		if jsonMediaType(in.Header("Content-Type")) {
			decoder := json.NewDecoder(bytes.NewReader(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})))
			decoder.UseNumber()
			if err := decoder.Decode(&raw); err != nil {
				return nil, BadJSON(decoder.InputOffset())
			}
		} else {
			raw = string(in.Body)
		}
	}
	if raw == nil {
		return nil, Invalid(Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	obj, ok := raw.(map[string]any)
	if !ok {
		return nil, Invalid(Issue{Type: "model_attributes_type", Loc: []any{"body"}, Input: raw, Msg: "Input should be a valid dictionary or object to extract fields from"})
	}
	return obj, nil
}
