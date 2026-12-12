package voiceproxy

import (
	"context"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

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
