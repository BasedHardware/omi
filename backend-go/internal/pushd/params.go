package pushd

import (
	"errors"
	"regexp"
	"strconv"
	"strings"
)

// Query parameter bounds and versions from utils/pusher_protocol.py.
const (
	MinSampleRate         = 8000
	MaxSampleRate         = 48000
	DefaultSampleRate     = 8000
	AudioTimelineProtocol = 2
	AudioCustodyVersion   = 1
)

// ErrParams is a query that FastAPI's validation refuses before the handshake: a missing
// uid or a non-integer integer parameter. The binary answers 403 without upgrading.
var ErrParams = errors.New("pushd: invalid query parameters")

// Params is the /v1/trigger/listen query. Optional integers are nil when absent.
type Params struct {
	UID                 string
	SampleRate          int
	ClientKind          string
	AudioTimeline       *int64
	AudioCustody        *int64
	RecordCloseProtocol *int64
}

// ParseParams reads the query the way FastAPI binds it: the last value of a repeated key
// wins, uid is required and integer parameters must parse as integers.
func ParseParams(query map[string][]string) (Params, error) {
	last := func(key string) (string, bool) {
		values := query[key]
		if len(values) == 0 {
			return "", false
		}
		return values[len(values)-1], true
	}
	uid, ok := last("uid")
	if !ok {
		return Params{}, ErrParams
	}
	p := Params{UID: uid, SampleRate: DefaultSampleRate, ClientKind: "unknown"}
	if kind, ok := last("client_kind"); ok {
		p.ClientKind = BoundedClientKind(kind)
	}
	if raw, ok := last("sample_rate"); ok {
		rate, err := parseInt(raw)
		if err != nil {
			return Params{}, ErrParams
		}
		p.SampleRate = int(rate)
	}
	for key, dst := range map[string]**int64{
		"audio_timeline": &p.AudioTimeline, "audio_custody": &p.AudioCustody,
		"record_close_protocol": &p.RecordCloseProtocol,
	} {
		raw, ok := last(key)
		if !ok {
			continue
		}
		value, err := parseInt(raw)
		if err != nil {
			return Params{}, ErrParams
		}
		*dst = &value
	}
	return p, nil
}

var queryInteger = regexp.MustCompile(`^[+-]?[0-9]+(_[0-9]+)*(\.0+)?$`)

func parseInt(raw string) (int64, error) {
	value := strings.TrimSpace(raw)
	if !queryInteger.MatchString(value) {
		return 0, ErrParams
	}
	whole, _, _ := strings.Cut(value, ".")
	whole = strings.ReplaceAll(whole, "_", "")
	// Pydantic counts a minus sign, but discards a plus sign and leading zeroes.
	size := len(strings.TrimLeft(whole, "+-0"))
	if strings.HasPrefix(whole, "-") {
		size++
	}
	if size > 4300 {
		return 0, ErrParams
	}
	n, err := strconv.ParseInt(whole, 10, strconv.IntSize)
	if errors.Is(err, strconv.ErrRange) {
		// FastAPI accepts large integers before the protocol checks their range.
		// Both saturated endpoints are outside every supported rate and version.
		return n, nil
	}
	return n, err
}

// BoundedClientKind normalizes and allowlists client_kind to Python's closed
// CLIENT_KINDS set (utils/journey_metrics_contract.py:92-148), falling back to
// "unknown" so untrusted query strings never cross downstream ports or metrics.
func BoundedClientKind(raw string) string {
	normalized := strings.ReplaceAll(strings.ReplaceAll(strings.ToLower(strings.TrimSpace(raw)), " ", "_"), "-", "_")
	if len(normalized) > 128 {
		normalized = normalized[:128]
	}
	switch normalized {
	case "mobile_android", "mobile_ios", "desktop_macos", "desktop_windows",
		"desktop_linux", "desktop_unknown_os", "web", "dart_mobile_unknown_os",
		"pi_mono_unknown_os", "unknown":
		return normalized
	default:
		return "unknown"
	}
}

// Admission is the post-accept decision for a valid query. Python accepts the socket first
// so listen sees a clean close frame instead of a failed upgrade.
type Admission struct {
	// Close is non-zero when the socket must close at once with this code and Reason.
	Close  int
	Reason string
	// TimelineV2 means the socket opted into audio-timeline v2 and must be sent the 202
	// acknowledgment before any other frame.
	TimelineV2 bool
}

// Admit checks the accepted socket's parameters in Python's order, then the drain state.
func Admit(p Params, draining bool) Admission {
	if p.SampleRate < MinSampleRate || p.SampleRate > MaxSampleRate {
		return Admission{Close: ClosePolicy, Reason: "Invalid sample rate"}
	}
	if p.AudioCustody != nil && *p.AudioCustody != AudioCustodyVersion {
		return Admission{Close: ClosePolicy, Reason: "Unsupported audio custody version"}
	}
	var a Admission
	if p.AudioTimeline != nil {
		if *p.AudioTimeline != AudioTimelineProtocol {
			return Admission{Close: ClosePolicy, Reason: "Unsupported audio timeline version"}
		}
		a.TimelineV2 = true
	}
	if draining {
		a.Close = CloseGoingAway
	}
	return a
}
