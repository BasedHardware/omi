// Command gpufeed runs a finite simulator or an explicit offline-model qualification.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"os"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gpuipc"
	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func main() {
	bench := flag.Bool("bench", false, "compare the serial Python pump and two/three Go-fed consumers")
	n := flag.Int("units", 36, "synthetic unit count (positional WAV files override this)")
	batchSize := flag.Int("batch-size", gpufeed.MaxBatchUnits, "maximum units per flight (1-8)")
	workers := flag.Int("workers", 2, "independent consumer processes for a single replay")
	mode := flag.String("mode", "sim", "sim or real (requires cached joint GPU image)")
	language := flag.String("language", "", "declared language of approved local WAVs")
	remote := flag.Bool("workerd", false, "one bounded dev workerd window instead of local WAVs")
	flag.Parse()
	ctx, stop := context.WithTimeout(context.Background(), 15*time.Minute)

	var err error
	switch {
	case flag.NFlag() == 0 && flag.NArg() == 0:
		err = errors.New("explicit mode (--bench, --mode, --workerd, or WAV inputs) required")
	case *batchSize < 1 || *batchSize > gpufeed.MaxBatchUnits:
		err = errors.New("batch size must be in [1,8]")
	case *mode != "sim" && *mode != "real", *mode == "real" && (*bench || *workers < 1 || *workers > 3), *mode == "sim" && (*remote || *language != ""):
		err = errors.New("invalid mode or worker count")
	case *remote:
		if *language != "" || flag.NArg() != 0 {
			err = errors.New("leased work cannot use local inputs")
		} else {
			err = devWindow(ctx, *workers, *batchSize)
		}
	case *mode == "real" && (flag.NArg() == 0 || *language == ""):
		err = errors.New("real replay requires WAV files and --language")
	default:
		var r replay
		r, err = inputs(*n, flag.Args())
		r.language = *language
		r.batchSize = *batchSize
		if err == nil {
			counts := []int{*workers}
			if *bench {
				counts = []int{2, 2, 3}
			}
			err = r.compare(ctx, counts, *bench)
		}
	}
	stop()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func (r replay) compare(ctx context.Context, counts []int, bench bool) error {
	var total float64
	for _, u := range r.units {
		total += float64(u.Samples) / 16000
	}
	fmt.Printf("units=%d audio_seconds=%.3f\n", len(r.units), total)
	base := 0.0
	for i, n := range counts {
		baseline := bench && i == 0
		stats, err := r.measure(ctx, n, baseline)
		if err != nil {
			return err
		}
		if stats.Published != len(r.units) || stats.Retired != 0 {
			return fmt.Errorf("incomplete replay: published=%d dropped=%d retired=%d", stats.Published, stats.Dropped, stats.Retired)
		}
		capacity := float64(stats.Elapsed) * float64(n)
		busy := float64(stats.Busy) / capacity
		empty := float64(stats.Empty) / capacity
		throughput := total / stats.Elapsed.Seconds()
		if base == 0 {
			base = throughput
		}
		fmt.Printf("baseline=%t workers=%d wall_s=%.4f busy_pct=%.4f empty_pct=%.4f ipc_ms_per_audio_h=%.4f audio_h_per_wall_h=%.4f multiplier=%.4f\n",
			baseline, n, stats.Elapsed.Seconds(), 100*busy, 100*empty, stats.IPC.Seconds()*3600000/total, throughput, throughput/base)
	}
	return nil
}

func (r replay) measure(ctx context.Context, n int, baseline bool) (out gpuipc.Stats, retErr error) {
	if n < 1 || n > 32 {
		return gpuipc.Stats{}, errors.New("workers must be in [1,32]")
	}
	workers := &group{real: r.language != "", language: r.language}
	defer func() { retErr = errors.Join(retErr, workers.close()) }()
	if err := workers.start(ctx, n, baseline); err != nil {
		return gpuipc.Stats{}, err
	}
	if baseline {
		return r.serial(ctx, workers.clients)
	}
	return gpuipc.Run(ctx, r, r.units, workers.clients, limitsFor(r.batchSize), clock.System{})
}

// Static per-process FIFO lanes model head-of-line blocking. The same PCM
// and jitter trace traverse the same wire; Python waits inside its own slot.
func (r replay) serial(ctx context.Context, clients []gpuipc.Client) (gpuipc.Stats, error) {
	var wg sync.WaitGroup
	slots := make([]gpuipc.Stats, len(clients))
	errs := make([]error, len(clients))
	start := time.Now()
	for i, c := range clients {
		wg.Go(func() {
			for j := i; j < len(r.units); j += len(clients) {
				u := r.units[j]
				fetch := time.Now()
				pcm, err := r.pcm(u)
				slots[i].Empty += time.Since(fetch)
				if err != nil {
					errs[i] = err
					return
				}
				t := time.Now()
				reply, _, err := c.Infer(ctx, u.ID, pcm, jitter(u.ID))
				if err != nil {
					errs[i] = err
					return
				}
				slots[i].IPC += time.Since(t) - reply.Wait - reply.Busy
				slots[i].Busy += reply.Busy
				slots[i].Empty += reply.Wait
				slots[i].Published++
			}
			slots[i].Elapsed = time.Since(start)
		})
	}
	wg.Wait()
	stats := gpuipc.Stats{Elapsed: time.Since(start)}
	for _, s := range slots {
		stats.IPC += s.IPC
		stats.Busy += s.Busy
		stats.Empty += s.Empty + stats.Elapsed - s.Elapsed
		stats.Published += s.Published
	}
	return stats, errors.Join(errs...)
}
