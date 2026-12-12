package paymentstail

import (
	"bytes"
	"encoding/json"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func invalid(name, kind, msg string) *apix.Error {
	loc := []any{"body"}
	if name != "" {
		loc = append(loc, name)
	}
	return apix.Invalid(apix.Issue{Loc: loc, Type: kind, Msg: msg})
}

func body(in apix.Input, optional bool) (map[string]json.RawMessage, error) {
	var fields map[string]json.RawMessage
	if len(bytes.TrimSpace(in.Body)) == 0 {
		if optional {
			return map[string]json.RawMessage{}, nil
		}
		return nil, invalid("", "missing", "Field required")
	}
	if !json.Valid(in.Body) {
		return nil, invalid("", "json_invalid", "JSON decode error")
	}
	if json.Unmarshal(in.Body, &fields) != nil || fields == nil {
		return nil, invalid("", "model_attributes_type", "Input should be a valid dictionary")
	}
	return fields, nil
}

func text(fields map[string]json.RawMessage, k string, minLen, maxLen int) (string, error) {
	raw, found := fields[k]
	if !found {
		return "", invalid(k, "missing", "Field required")
	}
	var val string
	if json.Unmarshal(raw, &val) != nil || string(raw) == "null" {
		return "", invalid(k, "string_type", "Input should be a valid string")
	}
	n := utf8.RuneCountInString(val)
	if n < minLen {
		return "", invalid(k, "string_too_short", "String too short")
	}
	if maxLen > 0 && n > maxLen {
		return "", invalid(k, "string_too_long", "String too long")
	}
	return val, nil
}

func readOrder(in apix.Input, kind string) (Order, error) {
	fields, err := body(in, kind == "cancel" || kind == "flow")
	if err != nil {
		return Order{}, err
	}
	keys := map[string][]string{
		"checkout": {"price_id", "promotion_code", "trial_days", "currency"},
		"upgrade":  {"price_id", "promotion_code", "switch_now", "first_year_offer", "proration_date", "expected_amount_due"},
		"monthly":  {"price_id", "expected_amount"},
		"cancel":   {"reason", "reason_details"},
		"flow":     {"reason"},
	}
	var order Order
	for _, k := range keys[kind] {
		raw, present := fields[k]
		switch k {
		case "price_id":
			order.Price, err = text(fields, k, 1, 255)
		case "expected_amount":
			if !present {
				return Order{}, invalid(k, "missing", "Field required")
			}
			if json.Unmarshal(raw, &order.Amount) != nil {
				return Order{}, invalid(k, "int_parsing", "Input should be a valid integer")
			}
			if order.Amount < 1 {
				return Order{}, invalid(k, "greater_than_equal", "Input should be greater than or equal to 1")
			}
		default:
			if present {
				err = optionalField(&order, k, raw)
			}
		}
		if err != nil {
			return Order{}, err
		}
	}
	return order, nil
}

func optionalField(o *Order, k string, raw json.RawMessage) error {
	if string(raw) == "null" && k != "switch_now" && k != "first_year_offer" {
		return nil
	}
	switch k {
	case "trial_days", "proration_date", "expected_amount_due":
		dst := map[string]any{"trial_days": &o.Trial, "proration_date": &o.Proration, "expected_amount_due": &o.Due}
		if json.Unmarshal(raw, dst[k]) != nil {
			return invalid(k, "int_parsing", "Input should be a valid integer")
		}
		if o.Trial != nil && *o.Trial < 1 {
			return invalid(k, "greater_than_equal", "Minimum trial is one day")
		}
		if o.Trial != nil && *o.Trial > 30 {
			return invalid(k, "less_than_equal", "Maximum trial is 30 days")
		}
	case "switch_now", "first_year_offer":
		dst := map[string]*bool{"switch_now": &o.Now, "first_year_offer": &o.FirstYear}
		if string(raw) == "null" || json.Unmarshal(raw, dst[k]) != nil {
			return invalid(k, "bool_parsing", "Input should be a valid boolean")
		}
	default:
		dst := map[string]*string{"currency": &o.Currency, "reason": &o.Reason, "reason_details": &o.Details, "promotion_code": &o.Promotion}
		if json.Unmarshal(raw, dst[k]) != nil {
			return invalid(k, "string_type", "Input should be a valid string")
		}
		if k == "currency" && !regexp.MustCompile("^[A-Za-z]{3}$").MatchString(o.Currency) {
			return invalid(k, "string_pattern_mismatch", "Invalid currency")
		}
	}
	return nil
}

func code(in apix.Input) (string, error) {
	fields, err := body(in, false)
	if err != nil {
		return "", err
	}
	value, err := text(fields, "code", 1, 64)
	return strings.ToUpper(strings.TrimSpace(value)), err
}
