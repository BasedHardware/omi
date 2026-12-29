package synchttp

import (
	"cmp"
	"context"
	"crypto/hmac"
	"encoding/base64"
	"encoding/json"
	"math"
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
	return p.matchesCapture(ctx, c, dev, id, files, true)
}

func (p Ports) matchesCapture(ctx context.Context, c apix.Call, dev, id string, files []Claim, requireActive bool) bool {
	if dev == "" || id == "" {
		return false
	}
	var row struct {
		Device  string    `firestore:"client_device_id"`
		Start   time.Time `firestore:"started_at"`
		Finish  any       `firestore:"finished_at"`
		Deleted bool      `firestore:"deleted"`
	}
	found, err := p.Store.Load(ctx, c, "conversations", id, &row)
	if err != nil || !found || row.Device != dev || requireActive && row.Deleted || row.Start.IsZero() {
		return false
	}
	finish, typed := row.Finish.(time.Time)
	if !typed && row.Finish != nil {
		if requireActive {
			return false
		}
		switch row.Finish {
		case "", false, int64(0), float64(0):
		default:
			return false
		}
	}
	if finish.IsZero() {
		finish = row.Start
	}
	lower := float64(row.Start.UnixMicro())/1e6 - 1800
	upper := min(float64(finish.UnixMicro())/1e6+1800, float64(p.Clock.Now().UnixMicro())/1e6+600)
	if requireActive {
		lower = float64(row.Start.Unix() - 1800)
		upper = min(float64(finish.Unix()+1800), float64(p.Clock.Now().Unix()+600))
	}
	for _, f := range files {
		stamp, ok := timestamp(f.Name)
		if !ok || stamp < lower || stamp > upper {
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
	if !p.matchesCapture(ctx, c, q.Device, q.Conversation, q.Files, false) {
		return detail(403, "Fresh capture provenance could not be verified")
	}
	// A manifest carries no session token. Python observes the current lease
	// in the serving cohort but never renews a token without a session.
	if p.LeaseServing != nil && p.LeaseServing(c.Tenant()) {
		var row fields
		if _, err := p.Store.Load(ctx, c, "conversations", q.Conversation, &row); err != nil {
			return captureUnavailable("Retain local audio and retry custody admission")
		}
	}
	const unavailable = "Fresh capture provenance is temporarily unavailable"
	for _, file := range q.Files {
		if strings.Contains(file.Name, "/") || file.Name == "." {
			return captureUnavailable(unavailable)
		}
	}
	claims, err := proofJSON(q.Files)
	if err != nil {
		return uploadError()
	}
	claimed, err := p.Cache.Manifest(ctx, c, q.Conversation, digest([]byte(claims)))
	if err != nil {
		return captureUnavailable(unavailable)
	}
	if !claimed {
		return detail(409, "Conversation fresh content was already claimed")
	}
	now := p.Clock.Now().Unix()
	data, err := proofJSON(envelope{q.Conversation, q.Device, now + 900, q.Files, now, c.Tenant(), 1})
	if err != nil {
		return uploadError()
	}
	encoded := base64.RawURLEncoding.EncodeToString([]byte(data))
	o := reply(200, fields{"manifest": encoded + "." + sign(p.Secret, encoded)})
	if p.validHandle(c.Tenant(), q) {
		if hint, e := p.Cache.WaitHint(ctx, c, q.Conversation); e == nil && hint {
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
	if math.IsInf(r.Sent, 1) || math.IsInf(r.Decided, 1) || math.IsInf(first, 1) || first > r.Decided+5 || r.Decided > r.Sent+5 || r.Sent-first > 7*86400 {
		return detail(422, "Invalid capture end")
	}
	if r.Kind == "disconnect" {
		r.Kind = "unknown"
	}
	now := float64(p.Clock.Now().UnixMicro()) / 1e6
	var speech any
	if r.Speech != nil {
		speech = *r.Speech
	}
	bound, err := p.Store.End(ctx, c, r.ID, fields{"end_type": r.Kind, "last_speech_at": speech, "end_decided_at": r.Decided,
		"end_at": min(now, r.Decided+(now-r.Sent)), "end_observed_at": now, "pending_wals": min(*r.Pending, 10000)})
	if err != nil {
		return captureUnavailable("Capture end is temporarily unavailable")
	}
	return reply(200, fields{"accepted": bound, "retry": !bound})
}

func endFields(data []byte) (endRequest, output) {
	m, o := bodyModel(data)
	if o.Status != 0 {
		return endRequest{}, o
	}
	r := endRequest{ID: m.text(m.data, "recording_session_id", 128, "", "body")}
	kind, present := m.data["end_type"]
	if !present {
		m.problem([]any{"body", "end_type"}, "missing", "Field required", m.data, nil)
	}
	if label, ok := kind.(string); ok {
		r.Kind = label
	}
	if present && !slices.Contains([]string{"disconnect", "user_initiated", "silence_backstop"}, r.Kind) {
		const expected = "'user_initiated', 'silence_backstop' or 'disconnect'"
		m.problem([]any{"body", "end_type"}, "literal_error", "Input should be "+expected, kind, fields{"expected": expected})
	}
	if m.data["last_speech_at"] != nil {
		speech := m.positive("last_speech_at")
		r.Speech = &speech
	}
	r.Decided = m.positive("end_decided_at")
	r.Sent = m.positive("sent_at")
	r.Pending = m.receiptNumber("pending_wals", 0, 100000)
	return r, m.result()
}

func captureUnavailable(message string) output {
	o := detail(503, message)
	o.Header = headers{"Retry-After": "30"}
	return o
}

// CaptureEndUnit serves the recording marker independently of upload admission.
func CaptureEndUnit(p Ports, stageValid bool) apix.Unit {
	return p.captureUnit("synchttp-capture-end", captureEnd, stageValid)
}

// CaptureManifestUnit binds fresh WAL claims to the authenticated device.
func CaptureManifestUnit(p Ports, stageValid bool) apix.Unit {
	return p.captureUnit("synchttp-capture-manifest", manifest, stageValid)
}

func (p Ports) captureUnit(name, path string, stageValid bool) apix.Unit {
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			if !stageValid {
				return captureUnavailable("Sync runtime stage is unavailable"), nil
			}
			if path == manifest {
				return p.probe(ctx, c, in, "POST"), nil
			}
			return p.end(ctx, c, in), nil
		}, func(o output) output { return o })
	policy := routePolicy("POST", path)
	policy.JSONBody = true
	policy.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: name, Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "POST", Pattern: path, Policy: policy, Handle: handle}}}
}
