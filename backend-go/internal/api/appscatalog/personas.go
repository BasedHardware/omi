package appscatalog

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const reasonPersonaMalformed apix.Reason = "persona_malformed"

// Personas reads the signed-in creator’s records in Firestore query order.
type Personas interface {
	FirstPersona(context.Context, apix.Call) (map[string]any, error)
	SourcePersonas(context.Context, apix.Call) ([]map[string]any, error)
}

type personaReads struct{ store Personas }

// PersonaUnit groups the two activity-recording owner reads.
func PersonaUnit(store Personas) apix.Unit {
	p := policy(true, apix.EffectPureRead)
	p.AuthActivity = apix.AuthWithActivityHooks
	s := personaReads{store}
	return apix.Unit{Name: "app-personas", Reasons: []apix.Reason{ReasonAppNotFound, reasonPersonaMalformed}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/personas", Policy: p, Handle: s.persona},
		{Method: "GET", Pattern: "/v1/apps/persona-sources", Policy: p, Handle: s.sources},
	}}
}

func (s personaReads) persona(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
	row, err := s.store.FirstPersona(ctx, call)
	if err != nil {
		return apix.Output{}, err
	}
	app, ok := BuildApp(row)
	if !ok || app.owner() != call.Tenant() {
		return noPersona()
	}
	detail := app.Detail
	wire := detailWire{baseWire: base(view{app: &app, owner: true, installs: app.Installs}), Email: detail.Email, MemoryPrompt: detail.MemoryPrompt, ChatPrompt: detail.ChatPrompt, PersonaPrompt: detail.PersonaPrompt, Twitter: detail.Twitter, PaymentProductID: detail.PaymentProductID, PaymentPriceID: detail.PaymentPriceID, PaymentLinkID: detail.PaymentLinkID, Reviews: []reviewWire{}}
	r := reader{fields: row}
	wire.MoneyMade = float(r.optFloat("money_made", nil))
	if row["usage_count"] != nil {
		wire.UsageCount = new(r.whole("usage_count"))
	}
	entries, null := r.objects("reviews")
	if null || r.bad {
		return noPersona()
	}
	for _, entry := range entries {
		v, valid := rules.BuildReview(entry)
		if !valid {
			return noPersona()
		}
		wire.Reviews = append(wire.Reviews, review(v))
	}
	if row["user_review"] != nil {
		fields, ok := row["user_review"].(map[string]any)
		if !ok {
			return noPersona()
		}
		v, valid := rules.BuildReview(fields)
		if !valid {
			return noPersona()
		}
		wire.UserReview = new(review(v))
	}
	return apix.Output{Body: wire}, nil
}

func noPersona() (apix.Output, error) {
	return apix.Output{}, refusal(statusNotFound, ReasonAppNotFound, "Persona not found")
}

type sourceWire struct {
	ID         string  `json:"id"`
	Name       string  `json:"name"`
	Private    bool    `json:"private"`
	Choice     *string `json:"private_sources"`
	Answered   bool    `json:"answered"`
	Rebuilding bool    `json:"rebuilding"`
	Locked     bool    `json:"prompt_locked"`
	IfPublic   bool    `json:"prompt_locked_if_public"`
}

// Present evaluates the truth of a stored Firestore value.
func Present(raw any) bool {
	switch v := raw.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case []any:
		return len(v) > 0
	case map[string]any:
		return len(v) > 0
	case int64:
		return v != 0
	case float64:
		return v != 0
	default:
		return true
	}
}

func containsSource(value any, needle string) bool {
	switch v := value.(type) {
	case []any:
		return slices.Contains(v, any(needle))
	case string:
		return strings.Contains(v, needle)
	case map[string]any:
		_, ok := v[needle]
		return ok
	default:
		return false
	}
}

func generatedPrompt(row map[string]any) bool {
	return containsSource(row["connected_accounts"], "omi") || containsSource(row["persona_rebuild"], "persona_prompt") || containsSource(row["persona_prompt"], generatedPromptMark)
}

func sourceChoice(row map[string]any) bool {
	caps, list := row["capabilities"].([]any)
	persona := list && slices.Contains(caps, any("persona"))
	if !persona && row["category"] != "personality-emulation" {
		return false
	}
	if generatedPrompt(row) || Present(row["persona_rebuild"]) || Present(row["retired_descriptions"]) {
		return true
	}
	if !persona && !Present(row["persona_prompt"]) && !Present(row["connected_accounts"]) {
		return false
	}
	description, valid := row["description"].(string)
	_, safe := row["safe_description"]
	_, avatar := row["avatar"].(string)
	_, email := row["email"]
	if !valid || description == "" || (!Present(row["updated_at"]) && !safe && (avatar || !email)) {
		return false
	}
	digest := sha256.Sum256([]byte(strings.Join(strings.Fields(description), " ")))
	return row["safe_description"] != hex.EncodeToString(digest[:])
}

func sourceView(id string, row map[string]any) (sourceWire, bool) {
	name, valid := row["name"].(string)
	if !valid && Present(row["name"]) {
		return sourceWire{}, false
	}
	v := sourceWire{ID: id, Name: name, Private: Present(row["private"]), Answered: Present(row["private_sources_answered_at"]), Rebuilding: Present(row["persona_rebuild"])}
	if row["private_sources"] != nil {
		choice, ok := row["private_sources"].(string)
		if !ok || (choice != "allowed" && choice != "public_only") {
			return sourceWire{}, false
		}
		v.Choice = &choice
	}
	v.Locked = text(v.Choice) == "public_only" && generatedPrompt(row)
	v.IfPublic = v.Locked || v.Choice == nil && generatedPrompt(row)
	return v, true
}

func (s personaReads) sources(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
	rows, err := s.store.SourcePersonas(ctx, call)
	if err != nil {
		return apix.Output{}, err
	}
	// Python's dict keeps the position of the first occurrence and the last value.
	ids := make([]string, 0, len(rows))
	byID := make(map[string]map[string]any)
	for _, row := range rows {
		id, ok := row["id"].(string)
		if !ok {
			return apix.Output{}, internalRefusal(reasonPersonaMalformed)
		}
		if _, exists := byID[id]; !exists {
			ids = append(ids, id)
		}
		byID[id] = row
	}
	result := make([]sourceWire, 0, len(ids))
	for _, id := range ids {
		row := byID[id]
		if malformedSources(row) {
			return apix.Output{}, internalRefusal(reasonPersonaMalformed)
		}
		if !sourceChoice(row) {
			continue
		}
		v, ok := sourceView(id, row)
		if !ok {
			return apix.Output{}, internalRefusal(reasonPersonaMalformed)
		}
		result = append(result, v)
	}
	return apix.Output{Body: result}, nil
}

// Python tests membership from left to right. A truthy scalar cannot
// be searched and fails only when the expression reaches it.
func malformedSources(row map[string]any) bool {
	for _, pair := range [][2]string{{"connected_accounts", "omi"}, {"persona_rebuild", "persona_prompt"}, {"persona_prompt", generatedPromptMark}} {
		value := row[pair[0]]
		switch value.(type) {
		case []any, string, map[string]any:
			if containsSource(value, pair[1]) {
				return false
			}
		default:
			if Present(value) {
				return true
			}
		}
	}
	_, ok := row["description"].(string)
	return Present(row["description"]) && !ok && (containsSource(row["capabilities"], "persona") || Present(row["connected_accounts"]) || Present(row["persona_prompt"]))
}
