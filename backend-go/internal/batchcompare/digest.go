package batchcompare

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strconv"
	"strings"
)

// ErrInvalidSeconds indicates a value outside the nonnegative decimal seconds format.
var ErrInvalidSeconds = errors.New("invalid decimal seconds")

// FormatSeconds rounds nonnegative decimal seconds to milliseconds, ties to
// even, using the supplied decimal digits directly.
func FormatSeconds(raw string) (string, error) {
	whole, fraction, _ := strings.Cut(raw, ".")
	if !decimalInteger(whole) || !validFraction(fraction) {
		return "", ErrInvalidSeconds
	}
	fraction += "0000"
	ms, err := strconv.ParseInt(whole+fraction[:3], 10, 64)
	if err != nil {
		return "", ErrInvalidSeconds
	}
	tie := fraction[3] == '5' && strings.Trim(fraction[4:], "0") == ""
	if fraction[3] > '5' || (fraction[3] == '5' && (!tie || ms%2 == 1)) {
		const maxMillis = 1<<63 - 1
		if ms == maxMillis {
			return "", ErrInvalidSeconds
		}
		ms++
	}
	tail := strconv.FormatInt(1000+ms%1000, 10)
	return strconv.FormatInt(ms/1000, 10) + "." + tail[1:], nil
}

func validFraction(fraction string) bool {
	return strings.IndexFunc(fraction, func(r rune) bool { return r < '0' || r > '9' }) < 0
}

// Segment is the plaintext view hashed by the emitter. Start and End are
// decimal seconds. Missing speaker and is_user use their model defaults.
type Segment struct {
	Text    string `json:"text"`
	Start   string `json:"start"`
	End     string `json:"end"`
	Speaker string `json:"speaker"`
	IsUser  bool   `json:"is_user"`
}

// TranscriptDigest computes the ordered transcript HMAC for one owner.
func TranscriptDigest(secret []byte, owner string, segments []Segment) (string, error) {
	normalized := make([]Segment, 0, len(segments))
	for _, segment := range segments {
		start, startErr := FormatSeconds(segment.Start)
		end, endErr := FormatSeconds(segment.End)
		if startErr != nil || endErr != nil || secondMillis(start) > secondMillis(end) {
			return "", ErrInvalidSeconds
		}
		segment.Start, segment.End = start, end
		if segment.Speaker == "" {
			segment.Speaker = "SPEAKER_00"
		}
		normalized = append(normalized, segment)
	}
	data, err := CanonicalJSON(normalized)
	if err != nil {
		return "", err
	}
	mac := hmac.New(sha256.New, OwnerDigestKey(secret, owner))
	if _, err := mac.Write(data); err != nil {
		return "", err
	}
	return hex.EncodeToString(mac.Sum(nil)), nil
}
