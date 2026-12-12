// Package transcribehttp defines the unmounted speech profile HTTP unit.
package transcribehttp

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ProfileStorage uses literal owner-prefixed object names. Upload must enforce
// the owner storage gate and return the public URL. Delete tolerates absence.
type ProfileStorage interface {
	Exists(context.Context, apix.Call, string) (bool, error)
	List(context.Context, apix.Call, string) ([]string, error)
	Sign(context.Context, apix.Call, string, time.Duration) (string, error)
	Upload(context.Context, apix.Call, string, []byte) (string, error)
	Delete(context.Context, apix.Call, string) error
}

// AudioAnalyzer isolates the streaming circuit, WAV decoder, VAD and voiceprint model.
// VAD returns the processed WAV and its header duration, or empty=true for silence.
type AudioAnalyzer interface {
	Available(context.Context, apix.Call) bool
	Inspect(context.Context, apix.Call, []byte) (rate int, seconds float64, err error)
	VAD(context.Context, apix.Call, []byte) (wav []byte, seconds float64, empty bool, err error)
	Embedding(context.Context, apix.Call, []byte) ([]float64, error)
}

// Records is bound to one authenticated request. Duration writes are best effort.
type Records interface {
	Duration() float64
	SaveDuration(float64)
	URL(string) (string, error)
	SaveURL(string, string) error
	SaveEmbedding([]float64) error
	Retract(person, memory string) ([]string, error)
}

// Ports supplies the dark unit's dependencies. Records must bind the caller's
// tenant and context to Redis and fenced document transactions.
type Ports struct {
	Storage ProfileStorage
	Audio   AudioAnalyzer
	Records func(context.Context, apix.Call) Records
}

// Unit builds the seven non-streaming routes without doing I/O.
func Unit(p Ports) (apix.Unit, error) {
	if p.Storage == nil || p.Audio == nil || p.Records == nil {
		return apix.Unit{}, errors.New("transcribehttp: incomplete ports")
	}
	read := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	cached, write := read, read
	cached.Effect = apix.EffectReadWithCache
	write.Effect = apix.EffectMutation
	upload := write
	upload.Headers = []string{"Content-Type"}
	upload.MaxBodyBytes = maxPart + (64 << 10)
	return apix.Unit{Name: "transcribehttp", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v3/speech-profile", Policy: read, Handle: apix.NoInputJSON(p.presence)},
		{Method: "GET", Pattern: "/v3/speech-profile/stt-availability", Policy: read, Handle: apix.NoInputJSON(p.available)},
		{Method: "GET", Pattern: "/v4/speech-profile", Policy: cached, Handle: apix.NoInputJSON(p.profile)},
		{Method: "GET", Pattern: "/v3/speech-profile/status", Policy: cached, Handle: apix.NoInputJSON(p.status)},
		{Method: "GET", Pattern: expand, Policy: cached, Handle: apix.Typed(personID, p.samples, jsonOutput[[]string])},
		{Method: "DELETE", Pattern: expand, Policy: write, Handle: apix.Typed(decodeDelete, p.remove, jsonOutput[object])},
		{Method: "POST", Pattern: "/v3/upload-audio", Policy: upload, Handle: apix.Typed(decodeFile, p.upload, jsonOutput[object])},
	}}, nil
}

const expand = "/v3/speech-profile/expand"

type object = map[string]any

func jsonOutput[T any](v T) apix.Output { return apix.Output{Body: v} }

func mainPath(c apix.Call) string { return c.Tenant() + "/speech_profile.wav" }

func prefix(c apix.Call, person string) string {
	if person != "" {
		return c.Tenant() + "/people_profiles/" + person + "/"
	}
	return c.Tenant() + "/additional_profile_recordings/"
}

func (p Ports) presence(ctx context.Context, c apix.Call) (object, error) {
	has, err := p.Storage.Exists(ctx, c, mainPath(c))
	return object{"has_profile": has}, err
}

func (p Ports) available(ctx context.Context, c apix.Call) (object, error) {
	return object{"available": p.Audio.Available(ctx, c)}, nil
}

func (p Ports) signed(ctx context.Context, c apix.Call, path string) (string, error) {
	r := p.Records(ctx, c)
	url, err := r.URL(path)
	if err != nil || url != "" {
		return url, err
	}
	url, err = p.Storage.Sign(ctx, c, path, time.Hour)
	if err == nil {
		err = r.SaveURL(path, url)
	}
	return url, err
}

func (p Ports) profile(ctx context.Context, c apix.Call) (object, error) {
	path := mainPath(c)
	exists, err := p.Storage.Exists(ctx, c, path)
	if err != nil || !exists {
		return object{"url": nil}, err
	}
	url, err := p.signed(ctx, c, path)
	return object{"url": url}, err
}

func (p Ports) status(ctx context.Context, c apix.Call) (object, error) {
	has, err := p.Storage.Exists(ctx, c, mainPath(c))
	if err != nil {
		return nil, err
	}
	var seconds float64
	if has {
		seconds = p.Records(ctx, c).Duration()
	}
	samples, err := p.samples(ctx, c, "")
	if err != nil {
		return nil, err
	}
	body, err := p.profile(ctx, c)
	if err != nil {
		return nil, err
	}
	duration := strconv.FormatFloat(seconds, 'f', -1, 64)
	if !strings.Contains(duration, ".") {
		duration += ".0"
	}
	body["has_profile"], body["duration_seconds"], body["sample_count"] = has, json.Number(duration), len(samples)
	return body, nil
}

func personID(in apix.Input) (string, *apix.Error) {
	person, _ := apix.QueryString(in, "person_id")
	return person, nil
}

func (p Ports) samples(ctx context.Context, c apix.Call, person string) ([]string, error) {
	dir := prefix(c, person)
	paths, err := p.Storage.List(ctx, c, dir)
	if err != nil {
		return nil, err
	}
	urls := make([]string, 0, len(paths))
	for _, path := range paths {
		if !strings.HasPrefix(path, dir) {
			return nil, errors.New("transcribehttp: unexpected sample prefix")
		}
		url, err := p.signed(ctx, c, path)
		if err != nil {
			return nil, err
		}
		urls = append(urls, url)
	}
	return urls, nil
}

type deletion struct{ person, memory, name string }

func decodeDelete(in apix.Input) (deletion, *apix.Error) {
	memory, issues := apix.QueryString(in, "memory_id")
	idx, more := apix.QueryInt(in, "segment_idx")
	if len(issues)+len(more) > 0 {
		return deletion{}, apix.Invalid(append(issues, more...)...)
	}
	person, _ := apix.QueryString(in, "person_id")
	if person == "null" {
		person = ""
	}
	return deletion{person, memory, memory + "_segment_" + strconv.Itoa(idx) + ".wav"}, nil
}

func (p Ports) remove(ctx context.Context, c apix.Call, d deletion) (object, error) {
	if err := p.Storage.Delete(ctx, c, prefix(c, d.person)+d.name); err != nil {
		return nil, err
	}
	if d.person != "" {
		paths, err := p.Records(ctx, c).Retract(d.person, d.memory)
		if err != nil {
			return nil, err
		}
		for _, path := range paths {
			if !strings.HasPrefix(path, c.Tenant()+"/") {
				continue
			}
			if err := p.Storage.Delete(ctx, c, path); err != nil {
				return nil, err
			}
		}
	}
	return object{"status": "ok"}, nil
}

// Reasons lists the unit-specific outcomes exposed to the shell.
func Reasons() []apix.Reason { return []apix.Reason{embeddingFailure} }
