package rules

import (
	"sort"
	"strconv"
	"strings"
	"time"
)

// Digest is SHA-256 as lower-case hexadecimal. The rules package may not import a hash, so
// the family passes crypto/sha256 in; the rules decide what is hashed.
type Digest func(data []byte) string

// Observation is one validated, normalized client observation.
type Observation struct {
	EventID    string
	OccurredAt string // iso_z form
	Day        string // UTC day of OccurredAt
	Platform   string
	Channel    string
	Family     string
	// Attributes is what is stored and returned: closed values only.
	Attributes map[string]any
	// ScreenCounters is set for the screen_task family only. Python keeps it in the
	// attributes under "_counters" while hashing and strips it before storing.
	ScreenCounters map[string]int64
	Dimensions     map[string]string
	Durations      map[string]int64
	Voice          *Voice
	ContentHash    string
	SeriesKey      string
}

// Voice is the per-turn summary a voice_turn observation adds to the voice rows.
type Voice struct {
	HealthEvent    string
	Outcome        string
	Reason         string
	Route          string
	Intent         string
	Population     string
	DurationMs     int64
	LatencyPresent bool
}

// Batch is a validated batch envelope.
type Batch struct {
	ID           string
	Observations []Observation
}

// ValidateBatch is validate_batch: it returns the normalized batch or the first contract
// failure, in the order Python checks. payload is the body decoded with UseNumber.
func ValidateBatch(payload any, now time.Time, digest Digest) (Batch, *ContractError) {
	body, fail := object(payload, "batch")
	if fail != nil {
		return Batch{}, fail
	}
	if fail := rejectUnknown(body, InEnvelopeKeys, "batch"); fail != nil {
		return Batch{}, fail
	}
	if !numberEquals(body["schema_version"], SchemaVersion) {
		return Batch{}, invalid("schema_version must be 1")
	}
	batchID, fail := uuidField(body["batch_id"], "batch_id")
	if fail != nil {
		return Batch{}, fail
	}
	raw, ok := body["observations"].([]any)
	if !ok || len(raw) == 0 {
		return Batch{}, invalid("observations must be a non-empty list")
	}
	if len(raw) > MaxObservations {
		return Batch{}, invalid("observations exceeds 100")
	}
	batch := Batch{ID: batchID, Observations: make([]Observation, 0, len(raw))}
	seen := make(map[string]string, len(raw))
	for index, item := range raw {
		observation, fail := validateObservation(item, index, now, digest)
		if fail != nil {
			return Batch{}, fail
		}
		if previous, repeated := seen[observation.EventID]; repeated && previous != observation.ContentHash {
			return Batch{}, &ContractError{
				Status: 409, Code: "telemetry_conflict", Message: "batch repeats event_id with a different payload",
			}
		}
		seen[observation.EventID] = observation.ContentHash
		batch.Observations = append(batch.Observations, observation)
	}
	return batch, nil
}

func validateObservation(item any, index int, now time.Time, digest Digest) (Observation, *ContractError) {
	raw, fail := object(item, "observation "+strconv.Itoa(index))
	if fail != nil {
		return Observation{}, fail
	}
	if len(CanonicalJSON(raw)) > MaxObservationBytes {
		return Observation{}, invalid("observation exceeds 4 KiB")
	}
	return normalizeObservation(raw, now, digest)
}

func normalizeObservation(raw map[string]any, now time.Time, digest Digest) (Observation, *ContractError) {
	if fail := rejectUnknown(raw, InObservationKeys, "observation"); fail != nil {
		return Observation{}, fail
	}
	occurred, fail := timestamp(raw["occurred_at"], now)
	if fail != nil {
		return Observation{}, fail
	}
	c := &check{}
	out := Observation{
		Platform: c.enum(raw["platform"], InPlatforms, "platform"),
		Channel:  c.enum(raw["channel"], InChannels, "channel"),
		Family:   c.enum(raw["family"], InFamilies, "family"),
	}
	attributes := c.object(raw["attributes"], "attributes")
	if c.fail != nil {
		return Observation{}, c.fail
	}
	fields := normalizeAttributes(out.Family, attributes, c)
	out.EventID = c.uuid(raw["event_id"], "event_id")
	if c.fail != nil {
		return Observation{}, c.fail
	}
	out.OccurredAt = IsoZ(occurred)
	out.Day = DayOf(occurred)
	out.Attributes, out.ScreenCounters = fields.attributes, fields.counters
	out.Dimensions, out.Durations, out.Voice = fields.dimensions, fields.durations, fields.voice
	out.ContentHash = contentHash(out, digest)
	out.SeriesKey = SeriesKey(out.Platform, out.Channel, out.Family, out.Dimensions)
	return out, nil
}

// contentHash is content_hash: the digest of the canonical occurred_at, platform, channel,
// family and attributes. For screen_task the hashed attributes still carry "_counters".
func contentHash(o Observation, digest Digest) string {
	attributes := o.Attributes
	if o.ScreenCounters != nil {
		attributes = make(map[string]any, len(o.Attributes)+1)
		for key, value := range o.Attributes {
			attributes[key] = value
		}
		attributes["_counters"] = o.ScreenCounters
	}
	return digest([]byte(CanonicalJSON(map[string]any{
		"occurred_at": o.OccurredAt,
		"platform":    o.Platform,
		"channel":     o.Channel,
		"family":      o.Family,
		"attributes":  attributes,
	})))
}

// SeriesKey is series_key: the canonical identity of one aggregate series.
func SeriesKey(platform, channel, family string, dimensions map[string]string) string {
	return CanonicalJSON(map[string]any{
		"platform": platform, "channel": channel, "family": family, "dimensions": dimensions,
	})
}

// fields is what a family normalizer produces.
type fields struct {
	attributes map[string]any
	counters   map[string]int64
	dimensions map[string]string
	durations  map[string]int64
	voice      *Voice
}

func normalizeAttributes(family string, attributes map[string]any, c *check) fields {
	switch family {
	case "upload":
		return normalizeUpload(attributes, c)
	case "conversation_processing":
		return normalizeConversation(attributes, c)
	case "capture_ingress":
		return normalizeIngress(attributes, c)
	case "capture_wedge":
		return normalizeWedge(attributes, c)
	case "device_session":
		return normalizeDevice(attributes, c)
	case "screen_task":
		return normalizeScreen(attributes, c)
	case "voice_turn":
		return normalizeVoice(attributes, c)
	case "device_signal":
		return normalizeDeviceSignal(attributes, c)
	default:
		return normalizeFallback(attributes, c)
	}
}

// check carries the first contract failure through a run of field checks, so a normalizer
// reads as the list of fields in the order Python validates them. After a failure every
// method returns a zero value and checks nothing.
type check struct {
	fail *ContractError
}

func (c *check) enum(value any, allowed func(string) bool, label string) string {
	if c.fail != nil {
		return ""
	}
	out, fail := enum(value, allowed, label)
	c.fail = fail
	return out
}

func (c *check) object(value any, label string) map[string]any {
	if c.fail != nil {
		return nil
	}
	out, fail := object(value, label)
	c.fail = fail
	return out
}

func (c *check) uuid(value any, label string) string {
	if c.fail != nil {
		return ""
	}
	out, fail := uuidField(value, label)
	c.fail = fail
	return out
}

func (c *check) boolean(value any, label string) bool {
	if c.fail != nil {
		return false
	}
	out, fail := boolean(value, label)
	c.fail = fail
	return out
}

func (c *check) integer(value any, label string, low, high int64) int64 {
	if c.fail != nil {
		return 0
	}
	out, fail := integer(value, label, low, high)
	c.fail = fail
	return out
}

// optionalDuration validates attributes[key] as a duration when the key is present.
func (c *check) optionalDuration(attributes map[string]any, key string) (int64, bool) {
	value, present := attributes[key]
	if !present || c.fail != nil {
		return 0, false
	}
	return c.integer(value, key, 0, StandardDurationMaxMs), c.fail == nil
}

// requireKeys is _require_keys: unknown keys first, then missing required keys.
func (c *check) requireKeys(attributes map[string]any, required, optional []string) {
	if c.fail != nil {
		return
	}
	allowed := func(key string) bool { return contains(required, key) || contains(optional, key) }
	if fail := rejectUnknown(attributes, allowed, "attributes"); fail != nil {
		c.fail = fail
		return
	}
	var missing []string
	for _, key := range required {
		if _, present := attributes[key]; !present {
			missing = append(missing, key)
		}
	}
	if len(missing) > 0 {
		sort.Strings(missing)
		c.fail = invalid("attributes missing " + strings.Join(missing, ", "))
	}
}

func contains(items []string, wanted string) bool {
	for _, item := range items {
		if item == wanted {
			return true
		}
	}
	return false
}

// dimensionPair is one (name, value) of _dimensions; skip marks a Python None.
type dimensionPair struct {
	name  string
	value string
	skip  bool
}

func dim(name, value string) dimensionPair { return dimensionPair{name: name, value: value} }

func dimBool(name string, value bool) dimensionPair {
	return dimensionPair{name: name, value: strconv.FormatBool(value)}
}

func dimensions(pairs ...dimensionPair) map[string]string {
	out := make(map[string]string, len(pairs))
	for _, pair := range pairs {
		if !pair.skip {
			out[pair.name] = pair.value
		}
	}
	return out
}

func latencyDurations(latency int64, present bool) map[string]int64 {
	if !present {
		return map[string]int64{}
	}
	return map[string]int64{"latency_ms": latency}
}

// numberEquals is Python's `value == want` for a decoded JSON value and an int: true for
// the integer and for a float literal of the same value (1.0 == 1), false for a bool.
func numberEquals(value any, want int64) bool {
	number, ok := numberOf(value)
	return ok && number == float64(want)
}
