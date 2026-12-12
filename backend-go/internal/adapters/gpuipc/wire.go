// Package gpuipc drives isolated, single-flight Unix socket consumers.
package gpuipc

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"net"
	"sync"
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
	checkedWork
	recheck
	granted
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

func readReply(r io.Reader, id uint64) (Reply, bool, error) {
	return readChecked(r, id, nil)
}

func readChecked(r io.Reader, id uint64, check func() error) (Reply, bool, error) {
	for {
		var h [13]byte
		if _, err := io.ReadFull(r, h[:]); err != nil {
			return Reply{}, true, err
		}
		size := int(binary.BigEndian.Uint32(h[:])) - 9
		if size < 0 || size > 4<<20 || binary.BigEndian.Uint64(h[5:]) != id {
			return Reply{}, true, errors.New("invalid reply envelope")
		}
		if h[4] == recheck && size == 0 && check != nil {
			if err := check(); err != nil {
				return Reply{}, true, err
			}
			continue
		}
		return terminalReply(r, h[4], size)
	}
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
	return c.infer(ctx, id, pcm, delay, nil)
}

func (c Client) infer(ctx context.Context, id uint64, pcm []byte, delay uint32, lease CheckedLease) (Reply, bool, error) {
	if err := ctx.Err(); err != nil {
		return Reply{}, false, err
	}
	if err := c.Conn.SetDeadline(c.Clock.Now().Add(2 * time.Minute)); err != nil {
		return Reply{}, true, err
	}
	if lease == nil {
		if err := writeFrame(c.Conn, work, id, pcm, delay); err != nil {
			return Reply{}, true, err
		}
	} else {
		if err := lease.RecheckGPU(ctx); err != nil {
			return Reply{}, false, err
		}
		if err := c.writeChecked(id, pcm, lease.Dispatch()); err != nil {
			return Reply{}, true, err
		}
	}
	return c.drain(ctx, id, lease)
}

func (c Client) drain(ctx context.Context, id uint64, lease CheckedLease) (Reply, bool, error) {
	ctx, lose := context.WithCancel(ctx)
	defer lose()
	var control sync.Mutex
	sent := make(chan error, 1)
	stop := context.AfterFunc(ctx, func() {
		control.Lock()
		defer control.Unlock()
		sent <- writeFrame(c.Conn, cancel, id, nil, 0)
	})
	var check func() error
	if lease != nil {
		check = func() error {
			if ctx.Err() != nil || lease.RecheckGPU(ctx) != nil {
				lose() // CANCEL is the negative answer. Drain the worker before reuse.
				return nil
			}
			control.Lock()
			defer control.Unlock()
			if ctx.Err() != nil {
				return nil
			}
			return writeFrame(c.Conn, granted, id, nil, 0)
		}
	}
	reply, retire, err := readChecked(c.Conn, id, check)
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
