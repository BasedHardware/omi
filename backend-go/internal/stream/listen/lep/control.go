package lep

import (
	"bytes"
	"encoding/json"
	"slices"
	"sort"
	"time"
)

// Bounds on edge_control's coalesce_ms.
const (
	MinCoalesce = 20 * time.Millisecond
	MaxCoalesce = 500 * time.Millisecond
)

const controlType = "edge_control"

// Upstream says what to do with one text message from Python.
type Upstream uint8

const (
	// UpstreamForward is any message but an edge_control: forward it to the client unchanged.
	UpstreamForward Upstream = iota
	// UpstreamControl is an edge_control. Never forward it. Apply it when it parsed, and count
	// it and keep the current settings when it did not.
	UpstreamControl
)

// Upstreams lists every Upstream.
func Upstreams() []Upstream { return []Upstream{UpstreamForward, UpstreamControl} }

// Control is a valid edge_control v1.
type Control struct {
	// Coalesce is the duration trigger from now on, MinCoalesce to MaxCoalesce.
	Coalesce time.Duration
	// VAD says whether batches carry VAD from now on.
	VAD bool
	// VADFrom is the first session sample whose window Python wants; set only with VAD.
	VADFrom uint64
	// HasVADFrom says whether VADFrom was sent.
	HasVADFrom bool
}

// ControlFault is why an edge_control was refused.
type ControlFault uint8

const (
	// ControlUnknownVersion means version is not 1.
	ControlUnknownVersion ControlFault = iota
	// ControlMissingField means a required field is absent.
	ControlMissingField
	// ControlBadField means a field has the wrong type, is null, or is out of range.
	ControlBadField
	// ControlUnknownField means a field v1 does not define is present.
	ControlUnknownField
)

// ControlFaults lists every ControlFault.
func ControlFaults() []ControlFault {
	return []ControlFault{ControlUnknownVersion, ControlMissingField, ControlBadField, ControlUnknownField}
}

// String is the error class name the golden vectors use.
func (f ControlFault) String() string {
	switch f {
	case ControlUnknownVersion:
		return "unknown_version"
	case ControlMissingField:
		return "missing_field"
	case ControlBadField:
		return "bad_field"
	case ControlUnknownField:
		return "unknown_field"
	}
	return "unknown"
}

// ControlError reports a refused edge_control and the field at fault. Field names are the
// contract's, never text from the message.
type ControlError struct {
	Fault ControlFault
	Field string
}

func (e *ControlError) Error() string {
	return "edge_control: " + e.Fault.String() + " " + e.Field
}

// controlFields are the fields edge_control v1 defines, sorted.
func controlFields() []string {
	return []string{"coalesce_ms", "type", "vad", "vad_from_sample", "version"}
}

// ParseUpstream classifies one text message from Python and, for an edge_control, parses
// it. A message is an edge_control when it is a JSON object whose "type" is the string
// "edge_control"; anything else, including text that is not JSON, is forwarded.
func ParseUpstream(text []byte) (Upstream, Control, error) {
	// Decide on the decoded "type": a byte search would miss a JSON escape in the key or
	// value. Only text that cannot be an object at all skips the parse.
	if !bytes.HasPrefix(bytes.TrimLeft(text, " \t\n\r"), []byte("{")) {
		return UpstreamForward, Control{}, nil
	}
	fields, ok := typedObject(text, controlType)
	if !ok {
		return UpstreamForward, Control{}, nil
	}
	c, err := parseControl(fields)
	return UpstreamControl, c, err
}

// typedObject returns text's fields when it is a JSON object whose "type" is the string kind.
func typedObject(text []byte, kind string) (map[string]json.RawMessage, bool) {
	var fields map[string]json.RawMessage
	if json.Unmarshal(text, &fields) != nil {
		return nil, false
	}
	var got string
	raw, ok := fields["type"]
	return fields, ok && json.Unmarshal(raw, &got) == nil && got == kind
}

func parseControl(fields map[string]json.RawMessage) (Control, error) {
	var version int
	if err := field(fields, "version", &version); err != nil {
		return Control{}, err
	}
	if version != 1 {
		return Control{}, &ControlError{Fault: ControlUnknownVersion, Field: "version"}
	}
	names := make([]string, 0, len(fields))
	for name := range fields {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		if _, known := slices.BinarySearch(controlFields(), name); !known {
			return Control{}, &ControlError{Fault: ControlUnknownField, Field: "unknown"}
		}
	}
	var c Control
	var ms int64
	if err := field(fields, "coalesce_ms", &ms); err != nil {
		return Control{}, err
	}
	// Compare in milliseconds first, so a huge value cannot wrap into range.
	if ms < MinCoalesce.Milliseconds() || ms > MaxCoalesce.Milliseconds() {
		return Control{}, &ControlError{Fault: ControlBadField, Field: "coalesce_ms"}
	}
	c.Coalesce = time.Duration(ms) * time.Millisecond
	if err := field(fields, "vad", &c.VAD); err != nil {
		return Control{}, err
	}
	if _, sent := fields["vad_from_sample"]; sent {
		if err := field(fields, "vad_from_sample", &c.VADFrom); err != nil {
			return Control{}, err
		}
		if !c.VAD {
			return Control{}, &ControlError{Fault: ControlBadField, Field: "vad_from_sample"}
		}
		c.HasVADFrom = true
	}
	return c, nil
}

// field decodes one required field strictly: present, not null, and exactly its JSON type
// (an integer field refuses 200.0 and 2e2).
func field[T int | int64 | uint64 | bool](fields map[string]json.RawMessage, name string, into *T) error {
	raw, ok := fields[name]
	if !ok {
		return &ControlError{Fault: ControlMissingField, Field: name}
	}
	if string(raw) == "null" || json.Unmarshal(raw, into) != nil {
		return &ControlError{Fault: ControlBadField, Field: name}
	}
	return nil
}
