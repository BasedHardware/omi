// Package batchcompare compares synthetic replay and shadow decision streams.
package batchcompare

// Schema is the decision record wire version.
const Schema = "batch-decision/v1"

// GoReplayEmitter is the wire name of the Go replay daemon.
const GoReplayEmitter = "go-replay" + "d"

// Record is the shared Python and Go decision wire format. Empty bags encode as
// objects and an empty External encodes as an array. Optional leaves are absent
// from bags; Reason and Edit are explicitly nullable.
type Record struct {
	Schema      string            `json:"schema"`
	Envelope    Envelope          `json:"envelope"`
	Key         Key               `json:"key"`
	Disposition string            `json:"disposition"`
	Reason      *string           `json:"reason"`
	Shared      map[string]any    `json:"shared"`
	Issued      map[string]any    `json:"issued"`
	Duration    map[string]string `json:"duration"`
	Instant     map[string]string `json:"instant"`
	Digest      map[string]string `json:"digest"`
	Edit        *Edit             `json:"edit"`
	External    []External        `json:"external"`
	Evidence    map[string]any    `json:"evidence"`
}

// Envelope identifies the origin and frozen inputs of a stream.
type Envelope struct {
	Side         string `json:"side"`
	Emitter      string `json:"emitter"`
	Route        string `json:"route"`
	ImplSHA      string `json:"impl_sha"`
	PolicyDigest string `json:"policy_digest"`
	Case         string `json:"case"`
	EmittedAt    string `json:"emitted_at"`
}

// Key is the within-case join key. Seq is the logical issue or script step.
type Key struct {
	Owner    string  `json:"owner"`
	Subject  Subject `json:"subject"`
	Boundary string  `json:"boundary"`
	Seq      uint64  `json:"seq"`
}

// Subject addresses a decision.
type Subject struct {
	Kind string `json:"kind"`
	ID   string `json:"id"`
}

// Edit records intended visible writes, with ordered units and parts.
type Edit struct {
	Conversation string   `json:"conversation"`
	Op           string   `json:"op"`
	Units        []string `json:"units"`
	Parts        []string `json:"parts"`
	FieldsSet    []string `json:"fields_set"`
	StatusValues []string `json:"status_values"`
	Transcript   string   `json:"transcript"`
	SpeechS      string   `json:"speech_s"`
}

// External describes one requested operation. Interval is either null or the
// two upload-clock bounds, in seconds. Identity accepts a string or integer.
type External struct {
	Op       string   `json:"op"`
	Service  string   `json:"service"`
	Identity any      `json:"identity"`
	AudioS   string   `json:"audio_s"`
	Interval []string `json:"interval"`
	Target   string   `json:"target"`
}
