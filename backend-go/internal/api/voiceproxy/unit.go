// Package voiceproxy stages the voice preference, model pick and legacy desktop feed routes.
package voiceproxy

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	// Name is the unit id in the parity registry.
	Name = "voice-proxy"
	// VoiceStoreUnavailable labels a failed voice preference read or write.
	VoiceStoreUnavailable apix.Reason = "voice_store_unavailable"
	pickUnavailable       apix.Reason = "model_pick_unavailable"
	feedUnavailable       apix.Reason = "release_feed_unavailable"
	noLiveRelease         apix.Reason = "no_live_release"
)

type empty struct{}

// ClientKeys preserves Python's distinction between unset and empty values.
type ClientKeys struct {
	Firebase *string `json:"firebase_api_key,omitempty"`
	Calendar *string `json:"google_calendar_api_key,omitempty"`
}

// DesktopUnit adds the two uncached public reads to the desktop client routes.
func DesktopUnit(voices VoicePrefs, keys ClientKeys, releases Releases) apix.Unit {
	unit := ClientUnit(voices, keys)
	unit.Reasons = append(unit.Reasons, feedUnavailable, noLiveRelease)
	ports := Ports{Releases: releases}
	public := apix.Policy{
		Effect: apix.EffectPureRead,
		Auth:   []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceDesktopUpdate,
		DataDomain: apix.DomainDesktopUpdates,
	}
	unit.Routes = append(unit.Routes,
		apix.Route{Method: "GET", Pattern: "/updates/latest", Policy: public,
			Handle: apix.Typed(nothing, ports.latest, jsonOutput)},
		apix.Route{Method: "GET", Pattern: "/download", Policy: public,
			Handle: apix.Typed(nothing, ports.download, rawOutput)},
	)
	return unit
}

// ClientUnit mounts only authenticated desktop settings and preferences.
func ClientUnit(voices VoicePrefs, keys ClientKeys) apix.Unit {
	uid := voicePolicy(apix.AuthWithActivityHooks)
	routes := Ports{Voices: voices}.voiceRoutes(uid)
	return apix.Unit{Name: Name, Reasons: []apix.Reason{VoiceStoreUnavailable}, Routes: append(routes, apix.Route{
		Method: "GET", Pattern: "/v1/config/api-keys", Policy: uid,
		Handle: apix.NoInputJSON(func(context.Context, apix.Call) (ClientKeys, error) { return keys, nil }),
	})}
}

func voicePolicy(activity apix.AuthActivityMode) apix.Policy {
	return apix.Policy{
		Effect: apix.EffectPureRead, AuthActivity: activity,
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
}

func (p Ports) voiceRoutes(uid apix.Policy) []apix.Route {
	write := uid
	write.Effect = apix.EffectMutation
	write.Headers = []string{"Content-Type"}
	write.MaxBodyBytes = 1 << 20
	write.JSONBody = true
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/tts/voices", Policy: uid,
			Handle: apix.Typed(nothing, catalogue, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/voice", Policy: uid,
			Handle: apix.Typed(nothing, p.getVoice, jsonOutput)},
		{Method: "PATCH", Pattern: "/v1/users/voice", Policy: write,
			Handle: apix.Typed(decodeVoice, p.setVoice, jsonOutput)},
	}
}

// Unit returns the six core routes, plus V4 with Approval A and a model port.
func Unit(ports Ports) (apix.Unit, error) {
	if ports.Voices == nil || ports.Releases == nil {
		return apix.Unit{}, errors.New("voiceproxy: voice and release stores are required")
	}
	public := apix.Policy{
		Effect: apix.EffectReadWithCache,
		Auth:   []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceDesktopUpdate,
		DataDomain: apix.DomainDesktopUpdates,
	}
	uid := voicePolicy(apix.AuthReadOnly)
	routes := ports.voiceRoutes(uid)
	routes = append(routes,
		apix.Route{Method: "GET", Pattern: "/appcast.xml", Policy: public,
			Handle: apix.Typed(decodePlatform, ports.appcast, rawOutput)},
		apix.Route{Method: "GET", Pattern: "/updates/latest", Policy: public,
			Handle: apix.Typed(nothing, ports.latest, jsonOutput)},
		apix.Route{Method: "GET", Pattern: "/download", Policy: public,
			Handle: apix.Typed(nothing, ports.download, rawOutput)},
	)
	if ports.ApprovalA && ports.Models != nil {
		model := uid
		model.Effect = apix.EffectReadWithCache
		routes = append(routes, apix.Route{Method: "GET", Pattern: "/v1/auto/model-pick", Policy: model,
			Handle: apix.Typed(nothing, ports.modelPick, jsonOutput)})
	}
	return apix.Unit{Name: Name, Routes: routes,
		Reasons: Reasons()}, nil
}

func nothing(apix.Input) (empty, *apix.Error) { return empty{}, nil }

func jsonOutput[T any](body T) apix.Output { return apix.Output{Body: body} }

func rawOutput(out apix.Output) apix.Output { return out }

type modelResponse struct {
	Provider    string     `json:"provider"`
	UpdatedAt   wireFloat  `json:"updated_at"`
	Detail      PickDetail `json:"detail"`
	Attribution string     `json:"attribution"`
}

func (p Ports) modelPick(ctx context.Context, call apix.Call, _ empty) (modelResponse, error) {
	if pythonStrip(call.Tenant()) == "" {
		return modelResponse{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Unauthorized"}
	}
	pick, err := p.Models.Current(ctx, call)
	if err != nil {
		return modelResponse{}, &apix.Error{Status: 503, Reason: pickUnavailable, Detail: "Model pick unavailable"}
	}
	return modelResponse{pick.Provider, wireFloat(pick.UpdatedAt), pick.Detail, "https://artificialanalysis.ai/"}, nil
}

// wireFloat retains the decimal point Python emits for whole numbers.
type wireFloat float64

func (f wireFloat) MarshalJSON() ([]byte, error) {
	value := strconv.FormatFloat(float64(f), 'f', -1, 64)
	if !strings.Contains(value, ".") {
		value += ".0"
	}
	return []byte(value), nil
}

// Reasons lists the closed set of route-specific metric outcomes.
func Reasons() []apix.Reason {
	return []apix.Reason{VoiceStoreUnavailable, pickUnavailable, feedUnavailable, noLiveRelease}
}

// VoicePrefs reads and merges the calling tenant's normalized assistant voice.
type VoicePrefs interface {
	Get(context.Context, apix.Call) (string, error)
	Set(context.Context, apix.Call, string) (string, error)
}

// Release is a validated live desktop release. An empty Channel represents staging
// in the appcast. Only an explicit stable channel is eligible for direct downloads.
type Release struct {
	Version, DownloadURL, ManualDownloadURL, Signature, PublishedAt, Channel string
	BuildNumber                                                              int64
	Changelog                                                                []string
	Critical                                                                 bool
}

// Releases supplies the live releases newest build first. Results are read-only.
type Releases interface {
	Live(context.Context, apix.Call) ([]Release, error)
}

// Pick is a daily model selection with its original scoring timestamp.
type Pick struct {
	Provider  string
	UpdatedAt float64
	Detail    PickDetail
}

// PickDetail is the provenance exposed by Python. A nil Scores omits the field.
type PickDetail struct {
	Reason string      `json:"reason,omitempty"`
	Scores *PickScores `json:"scores,omitempty"`
}

// PickScores keeps provider order and distinguishes a missing provider from score zero.
type PickScores struct {
	Gemini *float64 `json:"geminiFlashLive,omitempty"`
	GPT    *float64 `json:"gptRealtime2,omitempty"`
}

// ModelPick supplies the current model selection.
type ModelPick interface {
	Current(context.Context, apix.Call) (Pick, error)
}

// Ports separates the three independent sources. Supply Models only for a parity
// mount or after Approval A and a successful configuration of the vendor client.
type Ports struct {
	Voices    VoicePrefs
	Releases  Releases
	Models    ModelPick
	ApprovalA bool // Required for V4 even when Models is supplied.
}

// MarshalJSON retains Python's float format and the order of its provider table.
func (s PickScores) MarshalJSON() ([]byte, error) {
	return json.Marshal(struct {
		Gemini *wireFloat `json:"geminiFlashLive,omitempty"`
		GPT    *wireFloat `json:"gptRealtime2,omitempty"`
	}{Gemini: (*wireFloat)(s.Gemini), GPT: (*wireFloat)(s.GPT)})
}
