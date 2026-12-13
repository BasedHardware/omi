// Package gpuipc drives isolated, single-flight Unix socket consumers.
package gpuipc

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"net"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	work byte = iota + 1
	cancel
	result
	cancelled
	failed
	fatal
	checkedWork
	recheck
	granted
	flightStart
)

// Reply contains only runner measurements and the opaque structured output.
type Reply = gpufeed.Reply

// Client is exclusively owned by one dispatch at a time.
type Client struct {
	Conn  net.Conn
	Clock clock.Clock
}

func writeFrame(conn net.Conn, kind byte, id uint64, pcm []byte, delay uint32) error {
	if err := writeHeader(conn, kind, id, len(pcm), delay); err != nil {
		return err
	}
	if len(pcm) > 0 {
		_, err := conn.Write(pcm)
		return err
	}
	return nil
}

func writeHeader(conn net.Conn, kind byte, id uint64, size int, extra uint32) error {
	var h [17]byte
	n := 13
	if kind == work || kind == checkedWork {
		if kind == work && (size <= 0 || size%2 != 0 || size > 1800*gpufeed.BytesPerSecond) {
			return errors.New("invalid PCM length")
		}
		n += 4
		binary.BigEndian.PutUint32(h[13:], extra)
	}
	length := n - 4 + size
	if length < 9 || length > 1800*gpufeed.BytesPerSecond+13+1024 {
		return errors.New("invalid frame size")
	}
	binary.BigEndian.PutUint32(h[:4], uint32(length))
	h[4] = kind
	binary.BigEndian.PutUint64(h[5:], id)
	_, err := conn.Write(h[:n])
	return err
}

func readHeader(r io.Reader) (byte, uint64, int, error) {
	var h [13]byte
	if _, err := io.ReadFull(r, h[:]); err != nil {
		return 0, 0, 0, err
	}
	size := int(binary.BigEndian.Uint32(h[:])) - 9
	if size < 0 || size > 4<<20 {
		return 0, 0, 0, errors.New("invalid reply size")
	}
	return h[4], binary.BigEndian.Uint64(h[5:]), size, nil
}

// ErrInference marks a definitive worker failure, distinct from an ambiguous disconnect.
var ErrInference = errors.New("inference failed")

func terminalReply(r io.Reader, kind byte, size int) (Reply, bool, error) {
	if kind != result && size != 0 {
		return Reply{}, true, errors.New("unexpected payload")
	}
	switch kind {
	case cancelled:
		return Reply{}, false, context.Canceled
	case failed:
		return Reply{}, false, ErrInference
	case fatal:
		return Reply{}, true, ErrInference
	case result:
	default:
		return Reply{}, true, errors.New("unknown frame")
	}
	body := make([]byte, size)
	if _, err := io.ReadFull(r, body); err != nil {
		return Reply{}, true, err
	}
	var reply Reply
	if json.Unmarshal(body, &reply) != nil || reply.Busy < 0 || reply.Wait < 0 || len(reply.Result) == 0 || reply.Result[0] != '{' {
		return Reply{}, true, errors.New("malformed result")
	}
	return reply, false, nil
}

// Infer waits for the terminal reply even on lease loss. A broken transport
// is never reused. The second return value retires just this slot.
func (c Client) Infer(ctx context.Context, id uint64, pcm []byte, delay uint32) (Reply, bool, error) {
	req := newRequest(ctx, id, pcm, nil)
	req.delay = delay
	retire := c.exchange([]*request{req})
	return req.reply, retire, req.err
}

func (c Client) writeChecked(id uint64, pcm []byte, dispatch gpufeed.Dispatch) error {
	hints, err := json.Marshal(dispatch)
	if err != nil || len(pcm) == 0 || len(pcm)%2 != 0 || len(pcm) > 1800*gpufeed.BytesPerSecond {
		return errors.New("invalid dispatch")
	}
	size := len(hints)
	if size < 1 || size > 1024 {
		return errors.New("invalid hints")
	}
	if err = writeHeader(c.Conn, checkedWork, id, len(pcm)+size, uint32(size)); err != nil {
		return err
	}
	if _, err = c.Conn.Write(hints); err != nil {
		return err
	}
	_, err = c.Conn.Write(pcm)
	return err
}
