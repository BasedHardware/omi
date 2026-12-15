package synchttp

import (
	"context"
	"fmt"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ByteRange returns a half-open interval. Python clamps the requested
// end, accepts suffix ranges and rejects a list of ranges.
func ByteRange(spec string, size int) (int, int, bool) {
	raw, ok := strings.CutPrefix(spec, "bytes=")
	left, right, split := strings.Cut(raw, "-")
	if !ok || !split || strings.Contains(right, "-") {
		return 0, 0, false
	}
	last := size - 1
	if right != "" {
		n, err := strconv.Atoi(strings.TrimSpace(right))
		if err != nil {
			return 0, 0, false
		}
		if left == "" {
			return max(0, size-n), size, n > 0 && size > 0
		}
		last = min(n, last)
	}
	first, err := strconv.Atoi(strings.TrimSpace(left))
	return first, last + 1, err == nil && first >= 0 && first <= last
}

func download(req PlaybackRequest, r Playback) output {
	if r.Location != "" {
		if !strings.HasPrefix(r.Location, "https://storage.googleapis.com/") || strings.ContainsAny(r.Location, "\r\n") {
			return detail(502, "Audio location unavailable")
		}
		return output{Status: 307, Header: headers{"Location": r.Location}}
	}
	if r.State == "unavailable" && r.Poll == nil {
		return detail(404, "Audio is unavailable")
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
	if r.ObjectSize > 0 {
		size = r.ObjectSize
	}
	o := reply(200, nil)
	o.Header = headers{"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600",
		"Content-Disposition": fmt.Sprintf("attachment; filename=conversation_%s_audio_%s.%s", req.Conversation, req.FileID, ext)}
	data := r.Audio
	if req.Range != "" {
		start, end, valid := ByteRange(req.Range, size)
		if !valid {
			o.Status = 416
			o.Header["Content-Length"] = "0"
			o.Header["Content-Range"] = fmt.Sprintf("bytes */%d", size)
			return o
		}
		o.Status = 206
		o.Header["Content-Range"] = fmt.Sprintf("bytes %d-%d/%d", start, end-1, size)
		if r.ObjectSize == 0 {
			data = data[start:end]
		} else if len(data) != end-start {
			return unavailable()
		}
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
