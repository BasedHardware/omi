package voiceproxystore

import (
	"bufio"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"os/exec"
	"strings"
	"sync"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const eventLimit = 16 << 20

type pcm struct {
	lines   *bufio.Scanner
	pending []byte
	status  int
}

var errMalformed = errors.New("invalid speech stream")

func (p *pcm) Read(dst []byte) (int, error) {
	for len(p.pending) == 0 {
		event, err := p.next()
		if err != nil {
			return 0, err
		}
		if err = p.decode(event); err != nil {
			return 0, err
		}
	}
	n := copy(dst, p.pending)
	p.pending = p.pending[n:]
	return n, nil
}

func (p *pcm) next() (string, error) {
	var frame strings.Builder
	for p.lines.Scan() {
		line := p.lines.Text()
		if line == "" && frame.Len() > 0 {
			break
		}
		if data, ok := strings.CutPrefix(line, "data:"); ok {
			if frame.Len()+len(data) > eventLimit {
				return "", errMalformed
			}
			frame.WriteString(strings.TrimLeft(data, " \t"))
			frame.WriteByte('\n')
		}
	}
	if err := p.lines.Err(); err != nil {
		return "", err
	}
	if frame.Len() == 0 {
		return "", io.EOF
	}
	return frame.String(), nil
}

type element = map[string]any

func children(fields element, key string) ([]any, error) {
	v, ok := fields[key]
	if !ok {
		return nil, nil
	}
	a, valid := v.([]any)
	if !valid {
		return nil, errMalformed
	}
	return a, nil
}

func (p *pcm) decode(raw string) error {
	var event element
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.UseNumber()
	if !json.Valid([]byte(raw)) || decoder.Decode(&event) != nil || event == nil {
		return errMalformed
	}
	if v, ok := event["error"]; ok {
		obj, valid := v.(element)
		if !valid {
			return errMalformed
		}
		num, valid := obj["code"].(json.Number)
		if !valid {
			return errMalformed
		}
		if code, err := num.Int64(); err == nil && code >= 400 && code <= 599 {
			p.status = int(code)
		}
		return errMalformed
	}
	items, err := children(event, "candidates")
	if err != nil {
		return err
	}
	for _, v := range items {
		candidate, ok := v.(element)
		if !ok {
			return errMalformed
		}
		if content, exists := candidate["content"]; exists {
			if err = p.parts(content); err != nil {
				return err
			}
		}
	}
	return nil
}

func (p *pcm) parts(content any) error {
	fields, ok := content.(element)
	if !ok {
		return errMalformed
	}
	parts, err := children(fields, "parts")
	if err != nil {
		return err
	}
	for _, v := range parts {
		part, valid := v.(element)
		if !valid {
			return errMalformed
		}
		if err = p.inline(part["inlineData"]); err != nil {
			return err
		}
	}
	return nil
}

func (p *pcm) inline(inline any) error {
	var err error
	if inline == nil || inline == false || inline == "" {
		return nil
	}
	data, valid := inline.(element)
	if !valid {
		return errMalformed
	}
	if len(data) == 0 {
		return nil
	}
	mime, found := data["mimeType"].(string)
	if !found || !validPCM(mime) {
		return errMalformed
	}
	if value, present := data["data"]; present {
		encoded, isText := value.(string)
		if !isText || strings.ContainsAny(encoded, "\r\n") {
			return errMalformed
		}
		p.pending, err = base64.StdEncoding.AppendDecode(p.pending, []byte(encoded))
		if err != nil {
			return errMalformed
		}
	}
	return nil
}

func validPCM(mime string) bool {
	segments := strings.Split(strings.ToLower(mime), ";")
	if strings.TrimSpace(segments[0]) != "audio/l16" {
		return false
	}
	values := map[string]string{"codec": "pcm", "rate": "24000", "channels": "1"}
	for _, s := range segments[1:] {
		if key, v, ok := strings.Cut(s, "="); ok {
			values[strings.TrimSpace(key)] = strings.TrimSpace(v)
		}
	}
	return values["codec"] == "pcm" && values["channels"] == "1" && values["rate"] == "24000"
}

func openMP3(ctx context.Context, body io.ReadCloser, release func()) (voiceproxy.Audio, int) {
	var empty voiceproxy.Audio
	p := &pcm{lines: bufio.NewScanner(body), status: 502}
	p.lines.Buffer(nil, eventLimit)
	for len(p.pending) == 0 {
		event, err := p.next()
		if err != nil || p.decode(event) != nil {
			closeRejected(body)
			release()
			return empty, p.status
		}
	}
	cmd := exec.CommandContext(ctx, "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "pipe:0", "-codec:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "pipe:1")
	cmd.Stdin = p
	out, err := cmd.StdoutPipe()
	if err != nil || cmd.Start() != nil {
		closeRejected(body)
		release()
		return empty, 502
	}
	var waitErr error
	finish := sync.OnceFunc(func() {
		waitErr = errors.Join(body.Close(), out.Close(), cmd.Wait())
		release()
	})
	stop := context.AfterFunc(ctx, finish)
	buf := make([]byte, 16384)
	n, err := out.Read(buf)
	if err != nil || n == 0 {
		stop()
		finish()
		return empty, 502
	}
	return voiceproxy.Audio{Stream: func(_ context.Context, c apix.Call, w apix.StreamWriter) error {
		defer stop()
		streamErr := writeMP3(c, w, out, buf, n)
		finish()
		return errors.Join(streamErr, waitErr)
	}}, 200
}

func writeMP3(c apix.Call, w apix.StreamWriter, out io.Reader, buf []byte, n int) error {
	for {
		if err := c.Err(); err != nil {
			return err
		}
		if _, err := w.Write(buf[:n]); err != nil {
			return err
		}
		if err := w.Flush(); err != nil {
			return err
		}
		var err error
		n, err = out.Read(buf)
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}
	}
}
