package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gpuipc"
	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
)

type replay struct {
	batchSize int
	language  string
	units     []gpufeed.Unit
	paths     []string
}

func inputs(n int, paths []string) (replay, error) {
	if len(paths) > 0 {
		n = len(paths)
	}
	if n <= 0 || n > 100000 {
		return replay{}, errors.New("invalid unit count")
	}
	r := replay{paths: paths}
	for i := range n {
		samples := (30 + 15*(i%4)) * 16000
		if len(paths) > 0 {
			info, err := os.Stat(paths[i])
			if err != nil || !info.Mode().IsRegular() || info.Size() <= 44 || info.Size() > 1800*32000+44 {
				return replay{}, errors.New("invalid corpus file")
			}
			samples = int((info.Size() - 44) / 2)
		}
		id := uint64(i + 1)
		r.units = append(r.units, gpufeed.Unit{ID: id, Owner: id, Samples: samples, Fresh: true})
	}
	return r, nil
}

func (r replay) pcm(u gpufeed.Unit) (pcm []byte, retErr error) {
	if len(r.paths) == 0 {
		return make([]byte, 2*u.Samples), nil
	}
	f, err := os.Open(r.paths[u.ID-1])
	if err != nil {
		return nil, err
	}
	defer func() { retErr = errors.Join(retErr, f.Close()) }()
	body, err := io.ReadAll(io.LimitReader(f, int64(u.Samples)*2+45))
	if err != nil {
		return nil, err
	}
	return gpufeed.PCM(body, u.Samples, true)
}

func jitter(id uint64) uint32 {
	if id%11 == 1 {
		return 1800
	}
	return 100 + uint32(id*137%401)
}

type trial struct {
	r replay
	u gpufeed.Unit
}

func (r replay) Claim(ctx context.Context, u gpufeed.Unit) (context.Context, gpuipc.Lease, error) {
	return ctx, trial{r, u}, ctx.Err()
}

func (t trial) FetchDecrypt(ctx context.Context) ([]byte, bool, error) {
	if t.r.language == "" {
		select {
		case <-ctx.Done():
			return nil, false, ctx.Err()
		case <-time.After(time.Duration(jitter(t.u.ID)) * time.Millisecond):
		}
	}
	pcm, err := t.r.pcm(t.u)
	return pcm, false, err
}

func (t trial) Authorize(ctx context.Context) error {
	if t.r.language != "" {
		return ctx.Err()
	}
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(1800 * time.Millisecond):
		return nil
	}
}

func (t trial) Publish(ctx context.Context, reply gpuipc.Reply) error {
	if t.r.language != "" {
		var r struct {
			Outcome string `json:"outcome"`
		}
		if json.Unmarshal(reply.Result, &r) != nil || (r.Outcome != "success" && r.Outcome != "silence") {
			return errors.New("non-successful replay")
		}
	}
	return ctx.Err()
}
func (trial) Release() {}
