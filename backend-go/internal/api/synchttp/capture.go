package synchttp

import (
	"cmp"
	"context"
	"crypto/hmac"
	"encoding/base64"
	"encoding/json"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Claim binds the original filename and exact SHA256.
type Claim struct {
	Name   string `json:"name"`
	SHA256 string `json:"sha256"`
}

// Probe supplies the verified request context for retry hints.
type Probe struct {
	Conversation                                         string  `json:"conversation_id"`
	Files                                                []Claim `json:"files"`
	Device, Session, Handle, Ticket, Recovery, ContentID string  `json:"-"`
}

type envelope struct {
	Conversation string  `json:"conversation"`
	Device       string  `json:"device"`
	Expires      int64   `json:"exp"`
	Files        []Claim `json:"files"`
	Issued       int64   `json:"iat"`
	UID          string  `json:"uid"`
	Version      int     `json:"v"`
}

func device(in apix.Input) string {
	norm := func(key string) string { return strings.ToLower(strings.TrimSpace(in.Header(key))) }
	platform, hash := norm("X-App-Platform"), norm("X-Device-Id-Hash")
	if matches(`^(android|ios|linux|macos|web|windows)$`, platform) && matches(`^[0-9a-f]{8}$`, hash) {
		return platform + "_" + hash
	}
	return ""
}

// platform is resolve_client_device's platform. Python sends workerd none that is over 64 characters.
func platform(in apix.Input) string {
	name := strings.ToLower(strings.TrimSpace(in.Header("X-App-Platform")))
	if utf8.RuneCountInString(name) > 64 {
		return ""
	}
	return name
}

func (p Ports) trusted(ctx context.Context, c apix.Call, dev, id string, files []Claim) bool {
	if dev == "" || id == "" {
		return false
	}
	var row struct {
		Device  string    `firestore:"client_device_id"`
		Start   time.Time `firestore:"started_at"`
		Finish  time.Time `firestore:"finished_at"`
		Deleted bool      `firestore:"deleted"`
	}
	found, err := p.Store.Load(ctx, c, "conversations", id, &row)
	if err != nil || !found || row.Device != dev || row.Deleted || row.Start.IsZero() {
		return false
	}
	if row.Finish.IsZero() {
		row.Finish = row.Start
	}
	for _, f := range files {
		stamp, ok := timestamp(f.Name)
		if !ok || stamp < float64(row.Start.Unix()-1800) || stamp > float64(row.Finish.Unix()+1800) || stamp > float64(p.Clock.Now().Unix()+600) {
			return false
		}
	}
	return true
}

func (p Ports) verify(c apix.Call, b Batch, files []clip, token string) map[string]string {
	encoded, sig, ok := strings.Cut(token, ".")
	if !ok || b.Device == "" || b.Conversation == "" || !hmac.Equal([]byte(sig), []byte(sign(p.Secret, encoded))) {
		return nil
	}
	buf, err := base64.RawURLEncoding.DecodeString(encoded)
	var env envelope
	if err != nil || json.Unmarshal(buf, &env) != nil || env.Version != 1 || env.Device != b.Device || env.UID != c.Tenant() || env.Conversation != b.Conversation || env.Issued > b.Received.Unix()+60 || env.Expires < b.Received.Unix() || len(files) != len(env.Files) {
		return nil
	}
	hashes := map[string]string{}
	for _, f := range env.Files {
		hashes[f.Name] = strings.ToLower(f.SHA256)
	}
	for _, f := range files {
		if hashes[f.Name] == "" {
			return nil
		}
	}
	return hashes
}

func parseProbe(in apix.Input) (Probe, output) {
	q, o := manifestFields(in.Body)
	if o.Status != 0 {
		return q, o
	}
	for i, f := range q.Files {
		q.Files[i].SHA256 = strings.ToLower(f.SHA256)
	}
	slices.SortFunc(q.Files, func(a, b Claim) int {
		return cmp.Or(strings.Compare(a.Name, b.Name), strings.Compare(a.SHA256, b.SHA256))
	})
	q.Device = device(in)
	q.Session = query(in, "recording_session_id")
	q.Handle = in.Header("X-Omi-Wal-Retry")
	q.Ticket = in.Header("X-Omi-Wal-Coverage")
	q.Recovery = in.Header("X-Omi-Wal-Coverage-Recovery")
	return q, output{}
}

func (p Ports) probe(ctx context.Context, c apix.Call, in apix.Input, method string) output {
	q, o := parseProbe(in)
	if o.Status != 0 {
		return o
	}
	if method == "PUT" {
		if in.Header("X-Omi-Wal-Receipt") == "lookup" {
			return p.lookup(ctx, c, q)
		}
		return p.checkRetry(ctx, c, q)
	}
	return p.issue(ctx, c, q)
}

func (p Ports) issue(ctx context.Context, c apix.Call, q Probe) output {
	if !p.trusted(ctx, c, q.Device, q.Conversation, q.Files) {
		return detail(403, "Fresh capture provenance could not be verified")
	}
	if err := p.Processor.RenewCustody(ctx, c, q.Conversation); err != nil {
		return detail(503, "Retain local audio and retry custody admission")
	}
	claims, err := json.Marshal(q.Files)
	if err != nil {
		return uploadError()
	}
	claimed, err := p.Cache.Manifest(ctx, c, q.Conversation, digest(claims))
	if err != nil {
		return detail(503, "Fresh capture provenance is temporarily unavailable")
	}
	if !claimed {
		return detail(409, "Conversation fresh content was already claimed")
	}
	now := p.Clock.Now().Unix()
	data, err := json.Marshal(envelope{q.Conversation, q.Device, now + 900, q.Files, now, c.Tenant(), 1})
	if err != nil {
		return uploadError()
	}
	encoded := base64.RawURLEncoding.EncodeToString(data)
	o := reply(200, fields{"manifest": encoded + "." + sign(p.Secret, encoded)})
	if p.validHandle(c.Tenant(), q) {
		if retry, e := p.Aux.Retry(ctx, c, q); e == nil && retry > 0 {
			o.Header = headers{"X-Omi-Wal-Retry": "check"}
		}
	}
	return o
}

type endRequest struct {
	ID      string   `json:"recording_session_id"`
	Kind    string   `json:"end_type"`
	Speech  *float64 `json:"last_speech_at"`
	Decided float64  `json:"end_decided_at"`
	Sent    float64  `json:"sent_at"`
	Pending *int64   `json:"pending_wals"`
}

func (p Ports) end(ctx context.Context, c apix.Call, in apix.Input) output {
	r, o := endFields(in.Body)
	if o.Status != 0 {
		return o
	}
	if !p.CaptureEnd {
		return reply(200, fields{"accepted": false, "retry": false})
	}
	first := r.Decided
	if r.Speech != nil {
		first = *r.Speech
	}
	if first > r.Decided+5 || r.Decided > r.Sent+5 || r.Sent-first > 7*86400 {
		return detail(422, "Invalid capture end")
	}
	if r.Kind == "disconnect" {
		r.Kind = "unknown"
	}
	now := float64(p.Clock.Now().UnixMicro()) / 1e6
	bound, err := p.Store.End(ctx, c, r.ID, fields{"end_type": r.Kind, "last_speech_at": r.Speech, "end_decided_at": r.Decided,
		"end_at": min(now, r.Decided+(now-r.Sent)), "end_observed_at": now, "pending_wals": min(*r.Pending, 10000)})
	if err != nil {
		return detail(503, "Capture end is temporarily unavailable")
	}
	return reply(200, fields{"accepted": bound, "retry": !bound})
}

func endFields(data []byte) (endRequest, output) {
	m, o := bodyModel(data)
	if o.Status != 0 {
		return endRequest{}, o
	}
	r := endRequest{ID: m.text(m.data, "recording_session_id", 128, "", "body")}
	r.Kind = m.text(m.data, "end_type", 0, "", "body")
	if _, exists := m.data["end_type"]; exists && !slices.Contains([]string{"disconnect", "user_initiated", "silence_backstop"}, r.Kind) {
		const expected = "'user_initiated', 'silence_backstop' or 'disconnect'"
		m.problem([]any{"body", "end_type"}, "literal_error", "Input should be "+expected, r.Kind, fields{"expected": expected})
	}
	if m.data["last_speech_at"] != nil {
		speech := m.positive("last_speech_at")
		r.Speech = &speech
	}
	r.Decided = m.positive("end_decided_at")
	r.Sent = m.positive("sent_at")
	pending := m.pending()
	r.Pending = &pending
	return r, m.result()
}
