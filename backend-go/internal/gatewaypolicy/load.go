// Package gatewaypolicy is the policy plane of the LLM gateway: which lane and route a
// request gets, when it may fall back, how its time and output are budgeted, what it
// costs, how it is cached, and how reserved Gemini capacity is used.
//
// The decisions are pure functions in the rules package. This package loads the compiled
// configuration that export_config.py writes from the Python gateway's own loaders,
// refuses anything in it that it does not know, parses the operator switches once, and
// supplies the SHA-256 that three rules need. It has no ports: it reads no clock, opens no
// connection and holds no mutable state.
package gatewaypolicy

import (
	"bytes"
	"crypto/sha256"
	_ "embed" // the compiled configuration is embedded
	"encoding/hex"
	"encoding/json"
	"encoding/json/jsontext"
	"errors"
	"fmt"
	"io"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// Schema is the only document schema this package loads.
const Schema = "gateway-policy-config/v1"

//go:embed policy.json
var compiled []byte

// Compiled returns the configuration document built into the binary.
func Compiled() []byte {
	return bytes.Clone(compiled)
}

// Snapshot is a loaded configuration with its switches. It never changes: a new
// configuration is a new Snapshot, and a request keeps the one it started with.
type Snapshot struct {
	config   rules.Config
	switches rules.Switches
	digest   string
}

// Lookup reads one operator switch by name, as os.LookupEnv does.
type Lookup func(name string) (value string, set bool)

// Load decodes and validates a configuration document and parses the operator switches.
// It refuses an unknown field, an unknown name in a closed set, a missing rate, a route
// that does not fit its lane, and a switch it cannot read. Start-up is the only place a
// configuration problem is reported: no rule re-checks at request time.
func Load(document []byte, lookup Lookup) (*Snapshot, error) {
	var wire wireDocument
	decoder := json.NewDecoder(bytes.NewReader(document))
	decoder.DisallowUnknownFields()
	decoder.UseNumber()
	if err := decoder.Decode(&wire); err != nil {
		return nil, fmt.Errorf("gateway policy: decode: %w", err)
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return nil, errors.New("gateway policy: data after the document")
	}
	// The v1 decoder silently merges duplicate object members and replaces
	// invalid Unicode. Neither is safe for routing or rate configuration.
	if !jsontext.Value(document).IsValid() {
		return nil, errors.New("gateway policy: duplicate field or invalid Unicode")
	}
	if wire.Schema != Schema {
		return nil, fmt.Errorf("gateway policy: schema %q, want %q", wire.Schema, Schema)
	}
	config, err := convert(wire)
	if err != nil {
		return nil, fmt.Errorf("gateway policy: %w", err)
	}
	if err = rules.ValidateConfig(config); err != nil {
		return nil, fmt.Errorf("gateway policy: %w", err)
	}
	switches, err := ParseSwitches(config, lookup)
	if err != nil {
		return nil, fmt.Errorf("gateway policy: %w", err)
	}
	sum := sha256.Sum256(document)
	return &Snapshot{config: config, switches: switches, digest: "sha256:" + hex.EncodeToString(sum[:])}, nil
}

// Config returns an independent copy of the validated configuration.
func (s *Snapshot) Config() rules.Config {
	return s.config.Clone()
}

// Switches returns an independent copy of the operator switches parsed at load.
func (s *Snapshot) Switches() rules.Switches {
	sw := s.switches
	sw.FlexFirstLanes = maps.Clone(sw.FlexFirstLanes)
	sw.PTOverrides = maps.Clone(sw.PTOverrides)
	return sw
}

// Digest identifies the configuration document: "sha256:" and the hash of its bytes.
func (s *Snapshot) Digest() string {
	return s.digest
}
