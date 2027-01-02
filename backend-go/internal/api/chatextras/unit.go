// Package chatextras implements the unmounted chat and desktop HTTP unit.
package chatextras

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Ports are request-scoped dependencies supplied by a future composition root.
type Ports struct {
	Store        Store
	Journal      Journal
	Billing      Billing
	Retrieval    Retrieval
	Generator    Generator
	Judge        Judge
	Mint         Mint
	Media        Media
	Clock        clock.Clock
	Stopped      bool
	MinimumBuild int
	// Limits overrides the Python defaults with effective deployment ceilings.
	Limits         map[string]int64
	Shadow         bool
	OpenAI, Gemini bool
	// OpenAIVoiceMinimum maps "macos" and "windows" to the oldest app version still given
	// OpenAI voice. A platform without an entry refuses no one.
	OpenAIVoiceMinimum map[string]string
}

// Store owns counters and fenced writes.
type Store interface {
	NewID() (string, error)
	Hit(context.Context, apix.Call, string, int) (int64, int64, error)
	Record(context.Context, apix.Call, Usage) error
	Session(context.Context, apix.Call, Session) error
	SaveVideo(context.Context, apix.Call, File) error
	Undo(context.Context, apix.Call, string) (Receipt, error)
}

// Journal resolves the control generation and owner-scoped references.
type Journal interface {
	Generation(context.Context, apix.Call) (int64, error)
	Available(context.Context, apix.Call, string, string) (bool, error)
	DeferralID(string, string) string
}

// Unit registers only authenticated owner routes. Handler admission owns Redis counters.
func Unit(p Ports) apix.Unit {
	u := apix.Unit{Name: "chatextras", Reasons: Reasons()}
	add := func(method, path string, size int64, effect apix.Effect, h apix.HandlerFunc) {
		auth := []apix.AuthClass{apix.AuthFirebaseUser}
		var headers []string
		rate := apix.NoRateLimit()
		switch path {
		case "/v1/chat/materialize-prompts", "/v2/chat/materialize-prompts", "/v2/files/video", "/v1/screen-task/admission":
			auth = append(auth, apix.AuthAdminKeyUID)
		}
		switch path {
		case "/v2/realtime/session":
			rate = apix.RateLimit{
				Name: "realtime:session", Subject: apix.SubjectUID, Max: 360, Window: time.Hour, Outage: apix.OutageRefuse,
			}
			headers = []string{"X-App-Platform", "X-App-Version"}
		case "/v2/files/video":
			headers = []string{"Content-Type"}
		case "/v1/screen-task/gate", "/v1/screen-task/admission":
			headers = []string{"X-App-Platform", "X-App-Build", "X-App-Version", "User-Agent"}
		case "/v2/chat/generate-reply":
			headers = []string{"X-App-Platform"}
		}
		u.Routes = append(u.Routes, apix.Route{Method: method, Pattern: path, Handle: h, Policy: apix.Policy{
			Headers: headers, Auth: auth, Deletion: apix.GateEnforced, Effect: effect,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainChat, Timeout: apix.TimeoutDefault, RateLimit: rate, MaxBodyBytes: size}})
	}
	const read = apix.EffectPureRead
	const write = apix.EffectMutation
	add("POST", "/v1/chat-first/blocks/validate", 1<<20, read, p.validate)
	add("POST", "/v1/chat/materialize-prompts", 1<<20, read, p.materialize(1))
	add("POST", "/v2/chat/materialize-prompts", 1<<20, read, p.materialize(2))
	add("POST", "/v1/chat/deferrals", 1<<20, read, p.materialize(0))
	add("POST", "/v1/chat/receipts/{receipt_id}/undo", apix.BodyNone, write, p.undo)
	add("POST", "/v2/files/video", 32<<20, write, p.video)
	add("POST", "/v2/chat/generate-reply", 32<<20, write, p.generate)
	add("POST", "/v1/screen-task/gate", 1<<20, write, p.gate)
	add("GET", "/v1/screen-task/admission", apix.BodyNone, read, p.admission)
	add("POST", "/v2/realtime/session", 1<<20, write, p.session)
	add("POST", "/v2/realtime/usage", 1<<20, write, p.usage)
	return u
}

type object = map[string]any

const (
	reasonRefused    apix.Reason = "chat_refused"
	reasonDependency apix.Reason = "chat_dependency_failure"
)

// Reasons bounds the outcome labels emitted by this unit.
func Reasons() []apix.Reason { return []apix.Reason{reasonRefused, reasonDependency} }

func reply(status int, body any) apix.Output {
	o := apix.Output{Status: status, Body: body}
	if status >= 500 {
		o.Reason = reasonDependency
	} else if status >= 400 {
		o.Reason = reasonRefused
	}
	return o
}

func detail(status int, v any) apix.Output { return reply(status, object{"detail": v}) }

func invalid(field string) apix.Output {
	loc := []string{"body"}
	if field != "" {
		loc = append(loc, field)
	}
	return detail(422, []object{{"loc": loc, "msg": "Invalid input", "type": "value_error"}})
}

func decode(data []byte, dst any, strict bool) bool {
	d := json.NewDecoder(bytes.NewReader(data))
	if strict {
		d.DisallowUnknownFields()
	}
	d.UseNumber()
	return utf8.Valid(data) && d.Decode(dst) == nil && d.Decode(new(any)) == io.EOF
}

func length(s string) int { return utf8.RuneCountInString(s) }

func hasNull(body []byte, keys ...string) bool {
	var m object
	if !decode(body, &m, false) || m == nil {
		return true
	}
	for _, key := range keys {
		if v, ok := m[key]; ok && v == nil {
			return true
		}
	}
	return false
}

func response(o apix.Output) (apix.Output, error) { return o, nil }
