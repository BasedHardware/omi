package synchttp

import (
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Released phones stop sending a file for good when a 503 arrives 72 hours or more after
// its first one, unless the body code is record_capture_pending and X-Omi-Record-Retry is
// set (SCA-10562). This is backend/utils/sync/upload_retry_mark.py: change both together,
// and rerun testdata/record_retry_mark.py.
const (
	retryCode   = "record_capture_pending"
	retryHeader = "X-Omi-Record-Retry"
	retryValue  = "missing-jobs-v1"
	// A first refusal cannot precede the capture. The hour allows for clock skew.
	stoppableAge = 71 * 3600
	minRetryWait = 3600
)

var clockRun = regexp.MustCompile(`(?:^|_)clke[0-9a-z]{1,32}_[0-9.]+\.(?:bin|wav)$`)

// firstAffected is the first store build that stops a file. Close the range at the last
// build without the app fix (SCA-10563), as Python's AFFECTED_BUILDS does.
func firstAffected(platform string) (int, bool) {
	switch platform {
	case "ios":
		return 1898, true
	case "android":
		return 1901, true
	}
	return 0, false
}

// affectedClient is platform_build for a build that stops files, else "".
func affectedClient(header func(string) string) string {
	platform := strings.ToLower(strings.TrimSpace(header("X-App-Platform")))
	raw := strings.TrimSpace(header("X-App-Build"))
	first, known := firstAffected(platform)
	if !known || !matches(`^[0-9]{1,9}$`, raw) || number(raw) < first {
		return ""
	}
	return platform + "_" + strconv.Itoa(number(raw))
}

// stoppable reports a file old enough to be stopped, or whose clock cannot prove it is recent.
func (p Ports) stoppable(name string) bool {
	name = name[strings.LastIndexByte(name, '/')+1:]
	stamp, ok := timestamp(name)
	age := float64(p.Clock.Now().UnixMicro())/1e6 - stamp
	return !ok || age < 0 || age >= stoppableAge || clockRun.MatchString(name)
}

// mayBeStopped looks for one such file. No name, or a body that cannot be read to its end,
// cannot prove that every file is recent.
func (p Ports) mayBeStopped(r apix.Refusal) bool {
	if r.Named {
		return len(r.Files) == 0 || slices.ContainsFunc(r.Files, p.stoppable)
	}
	media, params, err := mime.ParseMediaType(r.Request("Content-Type"))
	if err != nil || media != "multipart/form-data" || params["boundary"] == "" || r.Upload == nil {
		return true
	}
	// Python has parsed the form before any refusal. Here only the part headers are kept.
	reader := multipart.NewReader(r.Upload, params["boundary"])
	for files := 0; ; {
		part, err := reader.NextRawPart()
		if errors.Is(err, io.EOF) && errors.Unwrap(err) == nil {
			return files == 0
		}
		if err != nil {
			return true
		}
		_, params, err := mime.ParseMediaType(part.Header.Get("Content-Disposition"))
		if err != nil {
			return true
		}
		if name, isFile := params["filename"]; isFile {
			files++
			if p.stoppable(name) {
				return true
			}
		}
	}
}

// plain is a JSON string, or "" for any other value.
func plain(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func setDefault(h headers, name, value string) {
	for key := range h {
		if strings.EqualFold(key, name) {
			return
		}
	}
	h[name] = value
}

// settle is the final form of one upload POST's 503.
func (p Ports) settle(r apix.Refusal) (headers, any) {
	h := r.Header
	if h == nil {
		h = headers{}
	}
	var original fields
	if json.Unmarshal(r.Body, &original) != nil {
		original = nil
	}
	code := plain(original["code"])
	reason := code
	if reason == "" {
		reason = "unknown" // As in Python, a shell refusal has no body code of its own.
	}
	client := affectedClient(r.Request)
	mark := func(outcome string) {
		if p.RetryMarked != nil {
			label := client
			if label == "" {
				label = "other"
			}
			p.RetryMarked("POST", outcome, label, reason)
		}
	}
	if code == retryCode {
		// No default Retry-After: on this answer it would pause the phone's other uploads.
		h[retryHeader] = retryValue
		mark("marked")
		return h, nil
	}
	setDefault(h, "Retry-After", "30")
	if client == "" {
		mark("plain")
		return h, nil
	}
	if !p.mayBeStopped(r) {
		mark("recent")
		return h, nil
	}
	mark("converted")
	message := plain(original["detail"])
	if message == "" {
		message = "Sync is temporarily unavailable; retain local audio"
	}
	seconds := 0
	for key, value := range h {
		switch {
		case strings.EqualFold(key, "Retry-After") && matches(`^[0-9]{1,9}$`, value):
			seconds = number(value)
		case strings.EqualFold(key, "X-Omi-Rate-Limit-Reason"), strings.EqualFold(key, "Content-Type"):
			// The app reads the reason before the body code and would still stop the file.
			delete(h, key)
		}
	}
	h[retryHeader] = retryValue
	return h, fields{"code": retryCode, "detail": message, "retry_after_seconds": max(seconds, minRetryWait)}
}

// settleProbe sends a file the phone could stop to the upload, whose answer carries the
// mark: released apps ignore the header on a probe. A receipt lookup keeps its answer, as in Python.
func (p Ports) settleProbe(in apix.Input, o output) output {
	if o.Status != 503 || in.Header("X-Omi-Wal-Receipt") == "lookup" {
		return o
	}
	q, invalid := parseProbe(in)
	if invalid.Status != 0 || !slices.ContainsFunc(q.Files, func(f Claim) bool { return p.stoppable(f.Name) }) {
		return o
	}
	if p.RetryMarked != nil {
		p.RetryMarked(probeMethod, "probe_to_upload", "other", "unknown")
	}
	return reply(204, nil)
}
