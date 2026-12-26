package syncstore

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"os/exec"
)

const walOpus = "omi-wal-uint32le-opus-v1"
const maxSource = 256 << 20

var errArtifact = errors.New("invalid capture audio")

func resampleTo(pcm []byte, rate, channels, target int) ([]byte, error) {
	if target < 8000 || target > 48000 || channels < 1 || channels > 2 {
		return nil, errArtifact
	}
	if rate < 8000 || rate > 48000 || len(pcm) == 0 || len(pcm)%(2*channels) != 0 {
		return nil, errArtifact
	}
	if rate == target && channels == 1 {
		return pcm, nil
	}
	count := (len(pcm)/(2*channels)-1)*target/rate + 1
	if count > maxSource/2 {
		return nil, errArtifact
	}
	out := make([]byte, count*2)
	sample := func(i int) int64 { return (int64(binary.LittleEndian.Uint16(pcm[i*2:])^0x8000) - 32768) << 16 }
	for i := range count {
		j, frac := i*rate/target, int64(i*rate%target)
		var total int64
		for c := range channels {
			at := j*channels + c
			v := sample(at)
			if frac != 0 {
				v = (v*(int64(target)-frac) + sample(at+channels)*frac) / int64(target)
			}
			total += v >> 16
		}
		if channels == 2 {
			total >>= 1
		}
		binary.LittleEndian.PutUint16(out[i*2:], uint16(total&65535))
	}
	return out, nil
}

func takePacket(raw []byte, wal bool) ([]byte, []byte, bool) {
	if len(raw) < 2 || wal && len(raw) < 4 {
		return nil, nil, false
	}
	header, size := 2, int(binary.LittleEndian.Uint16(raw))
	if wal {
		header, size = 4, int(binary.LittleEndian.Uint32(raw))
	}
	if size == 0 || size > 65536 || size > len(raw)-header {
		return nil, nil, false
	}
	return raw[header : header+size], raw[header+size:], true
}

type boundedPCM struct{ buf bytes.Buffer }

func (p *boundedPCM) Write(data []byte) (int, error) {
	if len(data) > maxSource-p.buf.Len() {
		return 0, errArtifact
	}
	return p.buf.Write(data)
}

func decodeFLAC(ctx context.Context, data []byte) ([]byte, error) {
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe", "-threads", "1", "-f", "flac", "-i", "pipe:0", "-map", "0:a:0", "-f", "s16le", "pipe:1")
	var out boundedPCM
	cmd.Stdin, cmd.Stdout = bytes.NewReader(data), &out
	if err := cmd.Run(); err != nil {
		return nil, errArtifact
	}
	return out.buf.Bytes(), nil
}
