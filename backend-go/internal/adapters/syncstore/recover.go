package syncstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const maxOriginal = 8 << 20

// Recover rechecks access after storage I/O, before handing audio to intake.
func (r Receipts) Recover(ctx context.Context, c apix.Call, q synchttp.Sparse, wire []byte) ([]byte, error) {
	if err := r.requireRead(ctx, c, q); err != nil {
		return nil, err
	}
	if len(wire) > maxOriginal {
		return nil, errPack
	}
	frames, missing, err := parseSparse(wire, q.Count)
	if err != nil {
		return nil, err
	}
	uid := c.Tenant()
	size := len(wire)
	deadline, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	lookupErr := r.candidates(deadline, uid, q, func(item *gcs.Object, span [2]int64) (bool, error) {
		wanted := missingFrames(frames, *q.First, span)
		if len(wanted) == 0 {
			return false, nil
		}
		table, raw, packErr := r.original(deadline, uid, item, span)
		if packErr != nil {
			return false, packErr
		}
		for _, i := range wanted {
			ordinal := *q.First + int64(i)
			packet, packetErr := table[ordinal-span[0]].packet(raw, q, ordinal, item.Metadata["format"] == walOpus)
			size += len(packet)
			if packetErr != nil || size > maxOriginal {
				return false, errPack
			}
			frames[i] = bytes.Clone(packet)
			missing--
		}
		return missing == 0, nil
	})
	if lookupErr != nil || missing != 0 {
		return nil, errPack
	}
	out, err := assemble(frames, size, q.SHA256)
	if err != nil {
		return nil, err
	}
	if err = r.requireRead(ctx, c, q); err != nil {
		return nil, err
	}
	return out, nil
}

func (r Receipts) requireRead(ctx context.Context, c apix.Call, q synchttp.Sparse) error {
	ok, err := r.checkRead(ctx, c, q)
	if err != nil {
		return err
	}
	if !ok {
		return errPack
	}
	return nil
}

func missingFrames(frames [][]byte, first int64, span [2]int64) []int {
	var wanted []int
	for i, p := range frames {
		ordinal := first + int64(i)
		if len(p) == 0 && ordinal >= span[0] && ordinal < span[1] {
			wanted = append(wanted, i)
		}
	}
	return wanted
}

func parseSparse(wire []byte, count int) ([][]byte, int, error) {
	frames := make([][]byte, count)
	missing := 0
	for i := range frames {
		if len(wire) < 4 {
			return nil, 0, errPack
		}
		n := int(binary.LittleEndian.Uint32(wire))
		wire = wire[4:]
		if n > 65536 || n > len(wire) {
			return nil, 0, errPack
		}
		if n == 0 {
			missing++
		}
		frames[i], wire = wire[:n], wire[n:]
	}
	if len(wire) != 0 || missing == 0 {
		return nil, 0, errPack
	}
	return frames, missing, nil
}

func (r Receipts) original(ctx context.Context, uid string, item *gcs.Object, span [2]int64) ([]frame, []byte, error) {
	table, rate, err := r.table(ctx, uid, item)
	if err != nil || item.Size == 0 || int64(len(table)) != span[1]-span[0] {
		return nil, nil, errPack
	}
	raw, err := r.readVerified(ctx, uid, item.Name, item, maxOriginal)
	if err != nil {
		return nil, nil, err
	}
	m := item.Metadata
	switch m["format"] {
	case walOpus:
		return table, raw, nil
	case "flac":
		if m["codec"] != "flac" {
			return nil, nil, errPack
		}
		raw, err = decodeFLAC(ctx, raw)
		if err != nil {
			return nil, nil, err
		}
	case "pcm16le":
	default:
		return nil, nil, errPack
	}
	input, err := strconv.Atoi(m["sample_rate"])
	if err != nil {
		return nil, nil, errPack
	}
	channels, err := strconv.Atoi(m["channels"])
	if err != nil {
		return nil, nil, errPack
	}
	raw, err = resampleTo(raw, input, channels, int(rate))
	return table, raw, err
}

func (f frame) packet(raw []byte, q synchttp.Sparse, ordinal int64, wal bool) ([]byte, error) {
	s := f.Source
	if s.Root != q.Root || s.Epoch == nil || *s.Epoch != *q.Epoch || s.First == nil || *s.First != ordinal {
		return nil, errPack
	}
	var at, n *int64
	var hash string
	if json.Unmarshal(f.Offset, &at) != nil || at == nil || json.Unmarshal(f.Bytes, &n) != nil || n == nil || json.Unmarshal(f.SHA256, &hash) != nil {
		return nil, errPack
	}
	// Python slices raw[at:at+length] before checking the packet digest.
	bound := func(i int64) int64 {
		if i < 0 {
			i += int64(len(raw))
		}
		return min(max(i, 0), int64(len(raw)))
	}
	end := *at + *n
	if *n > 0 && end < *at {
		end = math.MaxInt64
	}
	if *n < 0 && end > *at {
		return nil, errPack
	}
	start, stop := bound(*at), bound(end)
	if start >= stop {
		return nil, errPack
	}
	packet := raw[start:stop]
	if wal {
		if len(packet) <= 4 || int(binary.LittleEndian.Uint32(packet)) != len(packet)-4 {
			return nil, errPack
		}
		packet = packet[4:]
	}
	if len(packet) > 65536 || fmt.Sprintf("%x", sha256.Sum256(packet)) != hash {
		return nil, errPack
	}
	return packet, nil
}

func assemble(frames [][]byte, size int, digest string) ([]byte, error) {
	out := make([]byte, 0, size)
	for _, packet := range frames {
		n := len(packet)
		if n < 1 || n > 65536 {
			return nil, errPack
		}
		out = binary.LittleEndian.AppendUint32(out, uint32(n))
		out = append(out, packet...)
	}
	if fmt.Sprintf("%x", sha256.Sum256(out)) != digest {
		return nil, errPack
	}
	return out, nil
}
