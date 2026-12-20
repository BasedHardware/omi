package workerdclient

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
)

func (c *Client) settle(ctx context.Context, action string, fields map[string]any) error {
	var r struct {
		Version     int    `json:"version"`
		Disposition string `json:"disposition"`
		Changed     *bool  `json:"changed"`
	}
	if err := c.call(ctx, action, fields, &r); err != nil {
		return err
	}
	valid := false
	switch action {
	case "complete":
		valid = r.Disposition == "result_ready" || r.Disposition == "replay_same"
	case "fail", "release":
		valid = r.Disposition == "retry" || r.Disposition == "quarantine" || r.Disposition == "dead_letter"
	case "defer":
		valid = r.Disposition == "deferred"
	}
	if !valid || r.Changed == nil || *r.Changed == (r.Disposition == "replay_same") {
		return errors.New("invalid compute settlement")
	}
	return nil
}

func (a *Lease) settle(ctx context.Context, action string, fields map[string]any) error {
	if !a.terminal.CompareAndSwap(false, true) {
		return ErrLost
	}
	defer a.stop()
	return a.client.settle(ctx, action, fields)
}

func (a *Lease) deferWork(ctx context.Context, seconds float64, reason string) error {
	f := a.fields()
	f["admission_refused"] = true
	f["held_reason"] = reason
	f["retry_after_s"] = seconds
	return a.settle(ctx, "defer", f)
}

type result struct {
	Outcome  string                     `json:"outcome"`
	Payload  json.RawMessage            `json:"payload"`
	Language json.RawMessage            `json:"language_receipt"`
	Digest   string                     `json:"worker_image_digest"`
	Retry    float64                    `json:"retry_after_s"`
	Reason   string                     `json:"held_reason"`
	Evidence map[string]json.RawMessage `json:"evidence"`
}

func (a *Lease) fail(ctx context.Context, evidence map[string]json.RawMessage) error {
	f := a.fields()
	for k, v := range evidence {
		switch k {
		case "quarantine", "padded_retry", "worker_failure", "measured_held_vad_speech_seconds":
			f[k] = v
		case "worker_vad_receipt":
			if string(v) == "null" {
				continue
			}
			var vad map[string]any
			expected := fmt.Sprintf("%x", sha256.Sum256([]byte(fmt.Sprintf("memory:%d", a.id))))
			if json.Unmarshal(v, &vad) != nil || vad["input_uri_sha256"] != expected {
				return errors.New("unbound VAD receipt")
			}
			vad["input_uri_sha256"] = fmt.Sprintf("%x", sha256.Sum256([]byte(a.Item.Audio.URI)))
			f[k] = vad
		default:
			return errors.New("unknown failure evidence")
		}
	}
	return a.settle(ctx, "fail", f)
}

// Fail reports an explicit recoverable or fatal inference frame, never a transport ambiguity.
func (a *Lease) Fail(ctx context.Context) error {
	if err := a.recheck(ctx, false); err != nil {
		return err
	}
	return a.fail(ctx, nil)
}

// Publish stages a bound encrypted artifact and submits only its receipt under the live token.
func (a *Lease) Publish(ctx context.Context, reply gpufeed.Reply) error {
	var r result
	if json.Unmarshal(reply.Result, &r) != nil {
		return errors.New("malformed worker result")
	}
	if err := a.recheck(ctx, false); err != nil {
		return err
	}
	switch r.Outcome {
	case "defer":
		return errors.Join(errors.New("worker held"), a.deferWork(ctx, r.Retry, r.Reason))
	case "fail":
		return errors.Join(errors.New("worker failed"), a.fail(ctx, r.Evidence))
	case "success", "silence":
	default:
		return errors.New("unknown worker outcome")
	}
	var p struct {
		Audio  float64           `json:"audio_seconds"`
		Speech *float64          `json:"speech_seconds"`
		Words  []json.RawMessage `json:"words"`
	}
	if json.Unmarshal(r.Payload, &p) != nil || p.Speech == nil || p.Words == nil || math.Abs(p.Audio-a.Item.Seconds) > 1.0/16000 ||
		*p.Speech < 0 || *p.Speech > p.Audio || (r.Outcome == "silence") != (*p.Speech == 0) || (len(p.Words) == 0) != (*p.Speech == 0) {
		return errors.New("invalid worker evidence")
	}
	obj, err := a.client.objects.Stage(ctx, a.Owner, a.Segment, r.Payload)
	if err != nil {
		return err
	}
	if obj.Generation <= 0 || !strings.HasPrefix(obj.URI, "gs://") || strings.ContainsAny(obj.URI, "?#") {
		return errors.New("invalid staged generation")
	}
	if err = a.recheck(ctx, false); err != nil {
		return err
	}
	receipt := map[string]any{"operation": a.Operation, "object": obj, "outcome": r.Outcome, "speech_seconds": *p.Speech}
	if len(r.Language) > 0 && string(r.Language) != "null" {
		receipt["language_receipt"] = r.Language
	}
	if r.Digest != "" {
		receipt["worker_image_digest"] = r.Digest
	}
	f := a.fields()
	f["result"] = receipt
	return a.settle(ctx, "complete", f)
}
