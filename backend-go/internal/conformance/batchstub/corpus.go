// Package batchstub drives batch handlers with the offline replay corpus.
package batchstub

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"strings"
	"time"
)

var errInput = errors.New("unsupported replay input")

type Case struct {
	Version int             `json:"version"`
	Name    string          `json:"name"`
	Clock   caseClock       `json:"clock"`
	Policy  json.RawMessage `json:"policy"`
	Owners  []owner         `json:"owners"`
	Script  []Step          `json:"script"`
	Uploads []upload        `json:"uploads"`
	Audio   []audio         `json:"audio"`
	Replay  recognizerSpec  `json:"recognizer"`
}

type caseClock struct {
	Epoch time.Time `json:"epoch"`
	Mode  string    `json:"mode"`
}

type owner struct {
	Ref        string  `json:"ref"`
	ID         string  `json:"id"`
	Generation int64   `json:"privacy_generation"`
	Funding    funding `json:"funding"`
}

type funding struct {
	Generation int64 `json:"generation"`
	Exhausted  bool  `json:"exhausted"`
	OwnKey     bool  `json:"own_key"`
}

type upload struct {
	Ref              string          `json:"ref"`
	Owner            string          `json:"owner"`
	Capture          string          `json:"capture_at"`
	Conversation     string          `json:"conversation"`
	Device           string          `json:"device"`
	Mode             string          `json:"mode"`
	Audio            []string        `json:"audio"`
	DurationOverride json.RawMessage `json:"duration_override"`
	CaptureTrust     string          `json:"capture_time_trust"`
}

type audio struct {
	Ref     string  `json:"ref"`
	Digest  string  `json:"sha256"`
	Seconds float64 `json:"seconds"`
	Seed    int     `json:"seed"`
	Muted   []int   `json:"silent_repeats"`
}

type Step struct {
	Do         string `json:"do"`
	At         string `json:"at"`
	Upload     string `json:"upload"`
	Who        string `json:"who"`
	Owner      string `json:"owner"`
	Op         string `json:"op"`
	Generation int64  `json:"generation"`
	Exhausted  bool   `json:"exhausted"`
	Override   string `json:"override"`
}

type policyFlags struct {
	Flags struct {
		MaxUnitSeconds int `json:"max_unit_seconds"`
		LeaseSeconds   int `json:"lease_seconds"`
		MaxAttempts    int `json:"max_attempts"`
	} `json:"flags"`
}

func (c Case) flags() (policyFlags, error) {
	var flags policyFlags
	if c.Version != 1 || c.Name == "" || c.Clock.Epoch.IsZero() || c.Clock.Mode != "virtual" ||
		json.Unmarshal(c.Policy, &flags) != nil || flags.Flags.MaxUnitSeconds < 1 ||
		flags.Flags.LeaseSeconds < 1 || flags.Flags.LeaseSeconds > 3600 {
		return flags, errInput
	}
	return flags, nil
}

type interval struct {
	start, end float64
}

type piece struct {
	id       string
	upload   string
	owner    string
	capture  time.Time
	source   audio
	interval interval
}

func relative(raw string) (time.Duration, error) {
	if !strings.HasSuffix(raw, "s") || !strings.HasPrefix(raw, "+") && !strings.HasPrefix(raw, "-") {
		return 0, errInput
	}
	return time.ParseDuration(raw)
}

func split(capture time.Time, u upload, uid string, a audio, id string, capSeconds int) ([]piece, error) {
	size := float64(capSeconds)
	count := math.Ceil(a.Seconds / size)
	if !(count >= 1 && count <= 128) || a.Seconds > 7200 || a.Seed < 0 {
		return nil, errInput
	}
	pieces := make([]piece, 0, int(count))
	for i := range int(count) {
		start := size * float64(i)
		pieces = append(pieces, piece{
			id: unitID(id, i), upload: u.Ref, owner: uid,
			capture: capture.Add(time.Duration(start * float64(time.Second))),
			source:  a, interval: interval{start, min(start+size, a.Seconds)},
		})
	}
	return pieces, nil
}

func digest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}
