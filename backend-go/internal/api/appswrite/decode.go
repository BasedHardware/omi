package appswrite

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"math"
	"mime"
	"mime/multipart"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const formLimit = 21 << 20

func decode(op string) func(apix.Input) (request, *apix.Error) {
	return func(in apix.Input) (request, *apix.Error) {
		r := request{op: op, body: data{}}
		switch op {
		case "defaultPersona":
			return r, nil
		case "create", "persona":
			err := form(&r, in)
			return r, err
		case "review", "enable", "disable":
			id, issues := apix.QueryString(in, "app_id")
			if issues != nil {
				return r, apix.Invalid(issues...)
			}
			r.id = id
		case "editPersona":
			r.id = in.Path("persona_id")
		default:
			r.id = in.Path("app_id")
		}
		if !valid(r.id) {
			return r, refuse(422, "Invalid app ID")
		}
		err := r.fields(in)
		return r, err
	}
}

func (r *request) fields(in apix.Input) *apix.Error {
	switch r.op {
	case "visibility":
		private, issues := apix.QueryBool(in, "private")
		if issues != nil {
			return apix.Invalid(issues...)
		}
		r.body["private"] = private
	case "revoke":
		r.key = in.Path("key_id")
		if !valid(r.key) {
			return refuse(422, "Invalid key ID")
		}
	case "review", "reply", "edit":
		return r.reviewBody(in.Body)
	case "editPersona", "update":
		return form(r, in)
	}
	return nil
}

func invalid(k string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body", k}, Msg: "Invalid value"})
}

func (r *request) reviewBody(b []byte) *apix.Error {
	if err := json.Unmarshal(b, &r.body); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return apix.BadJSON(max(0, syntax.Offset-1))
		}
		return invalid("review")
	}
	if r.op == "reply" {
		if !valid(str(r.body, "reviewer_uid")) {
			return refuse(422, "Reviewer UID is required")
		}
		if strings.TrimSpace(str(r.body, "response")) == "" {
			return refuse(422, "Response is required")
		}
		return nil
	}
	for _, k := range []string{"review", "username", "response"} {
		if _, ok := r.body[k].(string); !ok && r.body[k] != nil {
			return invalid(k)
		}
	}
	n, ok := score(r.body["score"])
	if !ok {
		return invalid("score")
	}
	r.body["score"] = n
	return nil
}

func score(v any) (float64, bool) {
	n, ok := v.(float64)
	if raw, isString := v.(string); isString {
		var err error
		n, err = strconv.ParseFloat(strings.TrimSpace(raw), 64)
		ok = err == nil
	}
	return min(5, max(0, n)), ok && !math.IsNaN(n) && !math.IsInf(n, 0)
}

func form(r *request, in apix.Input) *apix.Error {
	field := "app_data"
	if r.op == "persona" || r.op == "editPersona" {
		field = "persona_data"
	}
	media, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil || media != "multipart/form-data" || params["boundary"] == "" {
		return invalid(field)
	}
	reader := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	return readParts(r, reader, field)
}

func readParts(r *request, reader *multipart.Reader, field string) *apix.Error {
	var raw []byte
	for {
		part, e := reader.NextPart()
		if errors.Is(e, io.EOF) {
			break
		}
		if e != nil {
			return invalid(field)
		}
		b, e := io.ReadAll(io.LimitReader(part, (10<<20)+1))
		if e != nil || len(b) > 10<<20 {
			return invalid(part.FormName())
		}
		switch part.FormName() {
		case field:
			raw = b
		case "file":
			if part.FileName() != "" {
				r.file = b
			}
		}
	}
	if (r.op == "create" || r.op == "persona") && r.file == nil {
		return invalid("file")
	}
	if json.Unmarshal(raw, &r.body) != nil || r.body == nil {
		return invalid(field)
	}
	return sanitize(r.body, r.op)
}

func sanitize(d data, op string) *apix.Error {
	create := op == "create" || op == "persona"
	for k, v := range d {
		switch k {
		case "name", "category", "author", "description", "image", "capabilities":
			if v == nil && !create {
				delete(d, k)
				continue
			}
		case "username", "connected_accounts":
			if v == nil && op == "editPersona" {
				delete(d, k)
				continue
			}
		case "disabled", "disabled_reason":
			if create {
				delete(d, k)
				continue
			}
		case "email", "private", "memory_prompt", "chat_prompt", "persona_prompt", "twitter", "external_integration", "proactive_notification", "is_paid", "price", "payment_plan", "thumbnails", "chat_tools", "source_code_url":
		default:
			delete(d, k)
			continue
		}
		if v != nil && !fieldType(k, v) {
			return invalid(k)
		}
	}
	return validateForm(d, op)
}

func validateForm(d data, op string) *apix.Error {
	if ext := obj(d["external_integration"]); ext != nil {
		if err := validateIntegration(ext); err != nil {
			return err
		}
	}
	if op == "create" || op == "persona" {
		if v, exists := d["private"]; exists && v == nil {
			return invalid("private")
		}
	}
	if op == "create" {
		if v, exists := d["connected_accounts"]; exists && v == nil {
			return invalid("connected_accounts")
		}
	}
	return validateCreate(d, op)
}

func validateCreate(d data, op string) *apix.Error {
	if op == "create" {
		if d["category"] == nil || d["description"] == nil || d["capabilities"] == nil {
			return invalid("app_data")
		}
		if d["is_paid"] == true {
			return paidFields(d)
		}
	}
	return nil
}

func fieldType(k string, v any) bool {
	switch k {
	case "private", "disabled", "is_paid":
		_, ok := v.(bool)
		return ok
	case "price":
		_, ok := v.(float64)
		return ok
	case "external_integration", "twitter", "proactive_notification":
		return obj(v) != nil
	case "chat_tools":
		return objects(v, "name", "description", "endpoint")
	case "connected_accounts", "capabilities", "thumbnails":
		if list(v) == nil {
			return false
		}
		for _, x := range list(v) {
			if _, ok := x.(string); !ok {
				return false
			}
		}
		return true
	default:
		_, ok := v.(string)
		return ok
	}
}

func paidFields(d data) *apix.Error {
	price, ok := d["price"].(float64)
	if !ok {
		return refuse(422, "App price is required")
	}
	if price < 0 {
		return refuse(422, "Price cannot be a negative value")
	}
	if d["payment_plan"] == nil {
		return refuse(422, "Payment plan is required")
	}
	return nil
}

func objects(v any, keys ...string) bool {
	rows := list(v)
	if rows == nil {
		return false
	}
	for _, row := range rows {
		for _, key := range keys {
			if _, ok := obj(row)[key].(string); !ok {
				return false
			}
		}
	}
	return true
}

func validateIntegration(ext data) *apix.Error {
	for k, v := range ext {
		if v == nil {
			continue
		}
		switch k {
		case "auth_steps":
			if !objects(v, "name", "url") {
				return invalid(k)
			}
		case "actions":
			if !objects(v, "action") {
				return invalid(k)
			}
		case "triggers_on", "webhook_url", "setup_completed_url", "setup_instructions_file_path", "app_home_url", "chat_tools_manifest_url", "mcp_server_url":
			if _, ok := v.(string); !ok {
				return invalid(k)
			}
		}
	}
	return nil
}
