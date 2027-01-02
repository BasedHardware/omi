package chatstream

import (
	"bytes"
	"encoding/json"
	"io"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type stream struct {
	check func() error
	w     apix.StreamWriter
	err   error
}

func (s *stream) frame(prefix, payload string) error {
	if s.err != nil {
		return s.err
	}
	if s.check() != nil {
		return s.check()
	}
	data := []byte(prefix + ": " + strings.ReplaceAll(payload, "\n", "__CRLF__") + "\n\n")
	n, err := s.w.Write(data)
	if err == nil && n != len(data) {
		err = io.ErrShortWrite
	}
	if err == nil {
		err = s.w.Flush()
	}
	s.err = err
	return err
}

func compact(v any) ([]byte, error) {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(b.Bytes(), []byte("\n")), nil
}
