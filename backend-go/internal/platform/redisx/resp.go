package redisx

import (
	"bufio"
	"errors"
	"io"
	"strconv"
	"strings"
)

// Bounds on what one reply may make this process allocate. Redis itself allows 512 MB
// strings; nothing a caller here reads is near these limits, so a larger reply is a protocol
// fault, not data.
const (
	maxBulkBytes  = 16 << 20
	maxArrayItems = 1 << 20
	maxDepth      = 8
)

var errProtocol = errors.New("redisx: malformed reply")

// encode writes one command as a RESP array of bulk strings.
func encode(w *bufio.Writer, args []string) error {
	header := func(kind byte, n int) error {
		b := append(w.AvailableBuffer(), kind)
		b = strconv.AppendInt(b, int64(n), 10)
		_, err := w.Write(append(b, '\r', '\n'))
		return err
	}
	if err := header('*', len(args)); err != nil {
		return err
	}
	for _, arg := range args {
		if err := header('$', len(arg)); err != nil {
			return err
		}
		if _, err := w.WriteString(arg); err != nil {
			return err
		}
		if _, err := w.WriteString("\r\n"); err != nil {
			return err
		}
	}
	return w.Flush()
}

// Value is one RESP2 reply: a string (simple or bulk), an integer, an array, or nil.
type Value struct {
	// Nil is true for a nil bulk string or nil array (a missing key).
	Nil   bool
	Str   string
	Int   int64
	Items []Value
}

// decode reads one RESP2 reply. Server errors (KindRejected or KindTransient)
// return a *CallError after consuming the complete reply. Other errors
// leave alignment unknown. The pool only reuses rejected or successful replies.
func decode(r *bufio.Reader, depth int) (Value, error) {
	if depth > maxDepth {
		return Value{}, errProtocol
	}
	line, err := readLine(r)
	if err != nil {
		return Value{}, err
	}
	if line == "" {
		return Value{}, errProtocol
	}
	body := line[1:]
	switch line[0] {
	case '+':
		return Value{Str: body}, nil
	case '-':
		return Value{}, replyError(body)
	case ':':
		n, err := strconv.ParseInt(body, 10, 64)
		if err != nil {
			return Value{}, errProtocol
		}
		return Value{Int: n}, nil
	case '$':
		return readBulk(r, body)
	case '*':
		return readArray(r, body, depth)
	}
	return Value{}, errProtocol
}

func readBulk(r *bufio.Reader, header string) (Value, error) {
	n, err := strconv.Atoi(header)
	if err != nil || n < -1 || n > maxBulkBytes {
		return Value{}, errProtocol
	}
	if n == -1 {
		return Value{Nil: true}, nil
	}
	buf := make([]byte, n+2)
	if _, err := io.ReadFull(r, buf); err != nil {
		return Value{}, err
	}
	if buf[n] != '\r' || buf[n+1] != '\n' {
		return Value{}, errProtocol
	}
	return Value{Str: string(buf[:n])}, nil
}

func readArray(r *bufio.Reader, header string, depth int) (Value, error) {
	n, err := strconv.Atoi(header)
	if err != nil || n < -1 || n > maxArrayItems {
		return Value{}, errProtocol
	}
	if n == -1 {
		return Value{Nil: true}, nil
	}
	items := make([]Value, 0, min(n, 1024))
	var firstErr error
	for range n {
		item, err := decode(r, depth+1)
		if _, ok := errors.AsType[*CallError](err); ok {
			// An error inside an array (EXEC) is one element's failure; keep reading so the
			// stream stays aligned, and report the first.
			if firstErr == nil {
				firstErr = err
			}
			items = append(items, Value{Nil: true})
			continue
		}
		if err != nil {
			return Value{}, err
		}
		items = append(items, item)
	}
	if firstErr != nil {
		return Value{}, firstErr
	}
	return Value{Items: items}, nil
}

// readLine reads a CRLF-terminated header line of bounded length.
func readLine(r *bufio.Reader) (string, error) {
	line, err := r.ReadSlice('\n')
	if errors.Is(err, bufio.ErrBufferFull) {
		return "", errProtocol
	}
	if err != nil {
		return "", err
	}
	if len(line) < 2 || line[len(line)-2] != '\r' {
		return "", errProtocol
	}
	return string(line[:len(line)-2]), nil
}

// replyError keeps only the error's leading code word ("WRONGTYPE", "NOSCRIPT"): the rest
// of a Redis error message can quote a key or a value.
func replyError(body string) error {
	code, _, _ := strings.Cut(body, " ")
	if code == "" || len(code) > 32 {
		code = "ERR"
	}
	switch code {
	case "LOADING", "TRYAGAIN", "MASTERDOWN", "CLUSTERDOWN":
		return &CallError{Kind: KindTransient, Code: code}
	}
	return &CallError{Kind: KindRejected, Code: code}
}
