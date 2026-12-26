package reviewstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// WithAudience uses the existing Dream rollout settings when a matching identity question needs them.
func (s *Store) WithAudience(getenv func(string) string) *Store {
	mode := strings.ToLower(strings.TrimSpace(getenv("DREAM_AGENT_ELIGIBILITY")))
	percent := 100
	if raw := strings.TrimSpace(getenv("DREAM_AGENT_PAID_PERCENT")); raw != "" {
		n, err := strconv.Atoi(raw)
		if err != nil || strings.Trim(raw, "0123456789") != "" {
			n = 0
		}
		percent = n
	}
	s.audience = DreamAudience{Mode: mode, PaidPercent: percent, PaidPlan: func(name string) bool {
		switch name {
		case "architect", "operator", "unlimited", "plus", "unlimited_v2":
			return true
		}
		return false
	}}
	switch strings.ToLower(strings.TrimSpace(getenv("MEMORY_UNDECIDED_VISIBLE"))) {
	case "off", "no", "false", "0":
		s.hideUndecided = true
	}
	s.stage = strings.ToLower(strings.TrimSpace(getenv("OMI_ENV_STAGE")))
	if s.stage == "" {
		s.stage = "local"
	}
	s.legacy = strings.Split(getenv("DREAM_AGENT_UID_ALLOWLIST"), ",")
	return s
}

func (s *Store) visibleDream(ctx context.Context, c apix.Call) (bool, error) {
	uid := c.Tenant()
	audience := s.audience
	var user map[string]any
	allowed := slices.ContainsFunc(s.legacy, func(value string) bool { return strings.TrimSpace(value) == uid })
	err := s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		profile, err := docstore.Doc("users", uid)
		if err != nil {
			return err
		}
		if _, err = tx.Get(profile, &user); err != nil {
			return err
		}
		if audience.Mode != "allowlist" && audience.Mode != "paid" {
			return nil
		}
		cohort, err := docstore.Doc("rollout_cohorts", uid)
		if err != nil {
			return err
		}
		var row map[string]any
		if _, err = tx.Get(cohort, &row); err != nil {
			return err
		}
		flags := asObject(asObject(row["cohorts"])[s.stage])
		if v, ok := flags["dream-agent"]; ok {
			allowed = v == true
		}
		return nil
	})
	audience.Allowlisted = func(string) bool { return allowed }
	return err == nil && audience.eligible(uid, user), err
}

func dreamQuestion(uid string, row map[string]any) bool {
	if row["dream_origin"] == true {
		return true
	}
	item := asObject(row["item"])
	source, ok := item["source_ref"].(string)
	quote, valid := item["quote"].(string)
	if !ok || !valid {
		return false
	}
	// uuid5 uses Python's JSON list including the spaces after separators.
	var parts []string
	for _, v := range []string{uid, "same_person", source, quote} {
		var buf bytes.Buffer
		enc := json.NewEncoder(&buf)
		enc.SetEscapeHTML(false)
		if err := enc.Encode(v); err != nil {
			return false
		}
		parts = append(parts, strings.TrimSuffix(buf.String(), "\n"))
	}
	seed := "[" + strings.Join(parts, ", ") + "]"
	return item["item_id"] == "same_person:"+uuid.NewSHA1(uuid.NameSpaceURL, []byte(seed)).String()
}

func optionalText(v any) bool {
	_, ok := v.(string)
	return ok || v == nil
}

func conversationCount(raw map[string]any) (int64, error) {
	count := int64(0)
	if v, set := raw["conversation_count"]; set {
		if text, ok := v.(string); ok {
			parsed, err := strconv.ParseInt(strings.TrimSpace(text), 10, 64)
			if err != nil {
				return 0, review.MalformedProjection()
			}
			v = parsed
		}
		n, ok := numericGeneration(v)
		if !ok || n < 0 {
			return 0, review.MalformedProjection()
		}
		count = n
	}
	return count, nil
}

func identitySummary(raw map[string]any) (map[string]any, error) {
	for _, key := range []string{"entity_id", "type", "name"} {
		if _, ok := raw[key].(string); !ok {
			return nil, review.MalformedProjection()
		}
	}
	if !optionalText(raw["subtitle"]) {
		return nil, review.MalformedProjection()
	}
	switch raw["type"] {
	case "person", "organization", "project":
	default:
		return nil, review.MalformedProjection()
	}
	count, err := conversationCount(raw)
	if err != nil {
		return nil, err
	}
	signals := []string{}
	if v, set := raw["signals"]; set {
		if list(v) == nil {
			return nil, review.MalformedProjection()
		}
		for _, value := range list(v) {
			signal, ok := value.(string)
			if !ok {
				return nil, review.MalformedProjection()
			}
			signals = append(signals, signal)
		}
	}
	return map[string]any{"entity_id": raw["entity_id"], "type": raw["type"], "name": raw["name"], "subtitle": raw["subtitle"], "conversation_count": count, "signals": signals}, nil
}

func identityItem(raw map[string]any) (map[string]any, error) {
	pair := asObject(raw["same_person"])
	left, err := identitySummary(asObject(pair["left"]))
	if err != nil {
		return nil, err
	}
	right, err := identitySummary(asObject(pair["right"]))
	if err != nil {
		return nil, err
	}
	date, ok := wireDate(raw["created_at"], false)
	_, hasID := raw["item_id"].(string)
	_, hasTitle := raw["title"].(string)
	_, reason := pair["reason"].(string)
	if !optionalText(raw["source_ref"]) || !optionalText(raw["quote"]) {
		return nil, review.MalformedProjection()
	}
	if !ok || !hasID || !hasTitle || !reason || raw["task"] != nil || raw["speaker"] != nil || raw["spelling"] != nil {
		return nil, review.MalformedProjection()
	}
	return map[string]any{"item_id": raw["item_id"], "kind": "same_person", "title": raw["title"], "created_at": date, "speaker": nil, "task": nil, "spelling": nil, "quote": raw["quote"], "source_ref": raw["source_ref"], "same_person": map[string]any{"left": left, "right": right, "reason": pair["reason"]}}, nil
}

func attentionSpent(row map[string]any) (bool, error) {
	v, ok := row["used"]
	if !ok {
		return false, nil
	}
	switch n := v.(type) {
	case int64:
		return n >= 3, nil
	case float64:
		return n >= 3, nil
	case bool:
		return false, nil
	case string:
		value, err := strconv.ParseInt(strings.TrimSpace(n), 10, 64)
		if err == nil {
			return value >= 3, nil
		}
	}
	return false, review.MalformedProjection()
}

func (a *page) proposals(s *Store, p *projection) error {
	day := s.clock.Now().UTC().Format(time.DateOnly)
	attention, err := p.get("review_attention", day)
	if err != nil {
		return err
	}
	if spent, e := attentionSpent(attention); e != nil || spent {
		return e
	}
	rows, err := p.pageRows(docstore.GroupScan{Collection: "review_proposals", Filters: []docstore.Filter{{Field: "status", Operator: "==", Value: "pending"}}, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, Limit: 100, FullDocument: true})
	if err != nil {
		return err
	}
	for _, candidate := range rows {
		if encrypted, ok := asObject(candidate.Fields["source"])["review_encrypted_v1"].(string); ok {
			// Preserve the nested datetime tags for the new offer.
			raw, e := s.codec.Open(a.uid, encrypted)
			if e != nil || !json.Valid(raw) {
				return review.MalformedProjection()
			}
			candidate.Fields["source"] = json.RawMessage(raw)
		}
		row, e := (&ChangesStore{codec: s.codec}).decodeJournal(a.uid, candidate.Fields)
		if e != nil {
			return e
		}
		a.questions = append(a.questions, row)
	}
	return nil
}

func (a *page) offer(ctx context.Context, c apix.Call, s *Store, row map[string]any) (bool, error) {
	raw := asObject(row["item"])
	kind, exists := raw["kind"]
	if !exists {
		return false, review.MalformedProjection()
	}
	if kind != "same_person" {
		return false, nil
	}
	item, err := identityItem(raw)
	if err != nil {
		return false, err
	}
	pair := asObject(item["same_person"])
	if !slices.Contains(a.identities, text(asObject(pair["left"])["entity_id"])) && !slices.Contains(a.identities, text(asObject(pair["right"])["entity_id"])) {
		return false, nil
	}
	if dreamQuestion(a.uid, row) {
		visible, e := s.visibleDream(ctx, c)
		if e != nil || !visible {
			return false, e
		}
	}
	row["item"] = item
	return s.commitOffer(ctx, c, row, item)
}

func (s *Store) commitOffer(ctx context.Context, c apix.Call, row, item map[string]any) (bool, error) {
	uid := c.Tenant()
	version, exists := row["evidence_version"]
	if !exists {
		return false, review.MalformedProjection()
	}
	ref, err := docstore.Doc("users", uid, "review_answers", fmt.Sprintf("%x", sha256.Sum256([]byte(text(item["item_id"])))))
	if err != nil {
		return false, err
	}
	offered := false
	err = s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		offered = false
		var previous map[string]any
		if _, e := tx.Get(ref, &previous); e != nil {
			return e
		}
		if _, e := (&ChangesStore{codec: s.codec}).decodeJournal(uid, previous); e != nil {
			return e
		}
		if previous["state"] == "applying" || (previous["state"] == "answered" || previous["state"] == "uncertain") && previous["version"] == version {
			return nil
		}
		data, e := s.encodeOffer(uid, row, item, version)
		if e != nil {
			return e
		}
		offered = true
		return tx.Set(ref, data)
	})
	return offered, err
}

func tagDates(value any) any {
	switch v := value.(type) {
	case time.Time:
		stamp, _ := wireDate(v, false)
		return taggedStamp(stamp)
	case map[string]any:
		for k, item := range v {
			v[k] = tagDates(item)
		}
	case []any:
		for i, item := range v {
			v[i] = tagDates(item)
		}
	}
	return value
}

func taggedStamp(stamp string) map[string]any {
	if prefix, ok := strings.CutSuffix(stamp, "Z"); ok {
		stamp = prefix + "+00:00"
	}
	return map[string]any{"__review_datetime__": stamp}
}

func (s *Store) encodeOffer(uid string, row, item map[string]any, version any) (map[string]any, error) {
	source, present := row["source"]
	if !present {
		source = map[string]any{}
	}
	data := map[string]any{"state": "offered", "version": version}
	payload := maps.Clone(item)
	payload["created_at"] = taggedStamp(text(item["created_at"]))
	source = tagDates(source)
	for key, value := range map[string]any{"item": payload, "source": source} {
		raw, e := json.Marshal(value)
		if e != nil {
			return nil, e
		}
		ciphertext, e := s.codec.Seal(uid, raw)
		if e != nil {
			return nil, e
		}
		data[key] = map[string]any{"review_encrypted_v1": ciphertext}
	}
	return data, nil
}
