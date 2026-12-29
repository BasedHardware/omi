package synchttp

import (
	"context"
	"fmt"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// byteRange returns a half-open interval. Python clamps the requested
// end, accepts suffix ranges and rejects a list of ranges.
func byteRange(spec string, size int) (int, int, bool) {
	raw, ok := strings.CutPrefix(spec, "bytes=")
	left, right, split := strings.Cut(raw, "-")
	if !ok || !split || strings.Contains(right, "-") {
		return 0, 0, false
	}
	last := size - 1
	if right != "" {
		n, valid := rangeNumber(right)
		if !valid {
			return 0, 0, false
		}
		if left == "" {
			return max(0, size-n), size, n > 0 && size > 0
		}
		last = min(n, last)
	}
	first, valid := rangeNumber(left)
	return first, last + 1, valid && first <= last
}

// Python int accepts underscores between decimal digits. Saturate only
// after validating the entire number, since ends and suffixes clamp to size.
func rangeNumber(raw string) (int, bool) {
	text := strings.TrimPrefix(strings.TrimSpace(raw), "+")
	n, digits := 0, 0
	digit := false
	for _, r := range text {
		if r == '_' && digit {
			digit = false
			continue
		}
		if r < '0' || r > '9' {
			return 0, false
		}
		digit = true
		digits++
		d := int(r - '0')
		if n > (math.MaxInt-d)/10 {
			n = math.MaxInt
		} else {
			n = 10*n + d
		}
	}
	return n, digit && digits <= 4300
}

func download(req PlaybackRequest, r Playback) output {
	if r.Location != "" {
		if !strings.HasPrefix(r.Location, "https://storage.googleapis.com/") || strings.ContainsAny(r.Location, "\r\n") {
			return detail(502, "Audio location unavailable")
		}
		return output{Status: 307, Header: headers{"Location": r.Location}}
	}
	if r.Missing {
		return detail(404, "Audio chunks not found in storage")
	}
	if r.Poll != nil {
		return reply(202, fields{"status": r.State, "poll_after_ms": r.Poll})
	}
	ext := r.Extension
	if ext == "" {
		ext = req.Format
	}
	size := len(r.Audio)
	o := reply(200, nil)
	o.Header = headers{"Accept-Ranges": "bytes", "Cache-Control": "private, no-store",
		"Content-Disposition": fmt.Sprintf("attachment; filename=conversation_%s_audio_%s.%s", req.Conversation, req.FileID, ext)}
	data := r.Audio
	if req.Range != "" {
		start, end, valid := byteRange(req.Range, size)
		if !valid {
			o.Status = 416
			o.Header["Content-Range"] = fmt.Sprintf("bytes */%d", size)
			return o
		}
		o.Status = 206
		o.Header["Content-Range"] = fmt.Sprintf("bytes %d-%d/%d", start, end-1, size)
		data = data[start:end]
	}
	o.Header["Content-Type"] = r.ContentType
	if ext == "pcm" && len(data) > 32<<20 {
		o.StreamWithCall = pcmStream(data)
	} else {
		o.Raw = data
	}
	return o
}

func pcmStream(data []byte) func(context.Context, apix.Call, apix.StreamWriter) error {
	return func(_ context.Context, call apix.Call, w apix.StreamWriter) error {
		for len(data) > 0 {
			if err := call.Err(); err != nil {
				return err
			}
			n, err := w.Write(data[:min(len(data), 64<<10)])
			if err != nil {
				return err
			}
			data = data[n:]
		}
		return nil
	}
}
