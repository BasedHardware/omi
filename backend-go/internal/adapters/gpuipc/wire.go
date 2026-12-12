// Package gpuipc drives isolated, single-flight Unix socket consumers.
package gpuipc

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"net"
	"time"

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
)

// Reply contains only runner measurements and the opaque structured output.
type Reply struct {
	Busy   time.Duration   `json:"busy_ns"`
	Wait   time.Duration   `json:"wait_ns"`
	Result json.RawMessage `json:"result"`
}

// Client is exclusively owned by one dispatch at a time.
type Client struct {
	Conn  net.Conn
	Clock clock.Clock
}

func writeFrame(conn net.Conn, kind byte, id uint64, pcm []byte, delay uint32) error {
	var h [17]byte
	n := 13
	if kind == work {
		if len(pcm) == 0 || len(pcm)%2 != 0 || len(pcm) > 1800*gpufeed.BytesPerSecond {
			return errors.New("invalid PCM length")
		}
		n += 4
		binary.BigEndian.PutUint32(h[13:], delay)
	}
	length := n - 4 + len(pcm)
	if length < 9 || length > 1800*gpufeed.BytesPerSecond+13 {
		return errors.New("invalid frame size")
	}
	binary.BigEndian.PutUint32(h[:4], uint32(length))
	h[4] = kind
	binary.BigEndian.PutUint64(h[5:], id)
	if _, err := conn.Write(h[:n]); err != nil {
		return err
	}
	if len(pcm) > 0 {
		_, err := conn.Write(pcm)
		return err
	}
	return nil
}

func readReply(r io.Reader, id uint64) (Reply, bool, error) {
	var h [13]byte
	if _, err := io.ReadFull(r, h[:]); err != nil {
		return Reply{}, true, err
	}
	size := int(binary.BigEndian.Uint32(h[:])) - 9
	if size < 0 || size > 4<<20 || binary.BigEndian.Uint64(h[5:]) != id {
		return Reply{}, true, errors.New("invalid reply envelope")
	}
	if h[4] != result {
		if size != 0 {
			return Reply{}, true, errors.New("unexpected payload")
		}
		switch h[4] {
		case cancelled:
			return Reply{}, false, context.Canceled
		case failed:
			return Reply{}, false, errors.New("inference failed")
		case fatal:
			return Reply{}, true, errors.New("fatal CUDA error")
		default:
			return Reply{}, true, errors.New("unknown frame")
		}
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
	if err := ctx.Err(); err != nil {
		return Reply{}, false, err
	}
	if err := c.Conn.SetDeadline(c.Clock.Now().Add(2 * time.Minute)); err != nil {
		return Reply{}, true, err
	}
	if err := writeFrame(c.Conn, work, id, pcm, delay); err != nil {
		return Reply{}, true, err
	}
	sent := make(chan error, 1)
	stop := context.AfterFunc(ctx, func() {
		sent <- writeFrame(c.Conn, cancel, id, nil, 0)
	})
	reply, retire, err := readReply(c.Conn, id)
	if !stop() {
		if sendErr := <-sent; sendErr != nil {
			return Reply{}, true, sendErr
		}
	}
	if ctx.Err() != nil {
		return Reply{}, retire, ctx.Err()
	}
	return reply, retire, err
}
