package main

import (
	"context"
	"errors"
	"fmt"
	"os"

	"google.golang.org/api/idtoken"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gpuipc"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workerdclient"
	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Forward only model and driver configuration. Storage and service identity stay in Go.
func workerEnv() []string {
	env := []string{"OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1", "HF_HUB_OFFLINE=1", "HF_HUB_DISABLE_TELEMETRY=1", "TRANSFORMERS_OFFLINE=1", "PYANNOTE_METRICS_ENABLED=0", "PYTHONNOUSERSITE=1"}
	for _, name := range []string{
		"PATH",
		"HOME",
		"LD_LIBRARY_PATH",
		"CUDA_VISIBLE_DEVICES",
		"CUDA_MPS_PIPE_DIRECTORY",
		"CUDA_MPS_LOG_DIRECTORY",
		"CUDA_MPS_PINNED_DEVICE_MEM_LIMIT",
		"PYTORCH_CUDA_ALLOC_CONF",
		"HF_HOME",
		"HF_HUB_CACHE",
		"TORCH_HOME",
		"BATCH_PIPELINE_MODEL_BATCH_SIZE",
		"BATCH_PIPELINE_ASR_CUDA_GRAPHS_ENABLED",
		"BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED",
		"BATCH_PIPELINE_FLIGHT_BATCHING_ENABLED",
		"BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED",
		"BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED",
		"BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED",
		"BATCH_PIPELINE_WORKER_SILENCE_DISPOSITION_ENABLED",
		"BATCH_PIPELINE_WORKER_VALIDATION_DISPOSITION_ENABLED",
		"BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED",
		"BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED",
	} {
		if value, ok := os.LookupEnv(name); ok {
			env = append(env, name+"="+value)
		}
	}
	return env
}

func limitsFor(size int) gpufeed.Limits {
	limits := gpufeed.DefaultLimits()
	limits.BatchSize = size
	limits.AheadPerConsumer = max(4, 3*size)
	return limits
}

func devWindow(ctx context.Context, n, size int) (retErr error) {
	origin, audience := os.Getenv("GPUFEED_DEV_ORIGIN"), os.Getenv("GPUFEED_DEV_AUDIENCE")
	if origin == "" || audience == "" || os.Getenv("ENVIRONMENT") != "dev" {
		return errors.New("explicit dev environment, origin and audience required")
	}
	service, err := gcs.NewService(ctx)
	if err != nil {
		return errors.New("dev storage unavailable")
	}
	objects, err := workerdclient.NewSessionObjects(service.Objects, os.Getenv("GPUFEED_DEV_BUCKET"), os.Getenv("GPUFEED_DEV_NAMESPACE"), os.Getenv("ENCRYPTION_SECRET"))
	if err != nil {
		return err
	}
	source, err := idtoken.NewTokenSource(ctx, audience)
	if err != nil {
		return errors.New("dev identity unavailable")
	}
	client, err := workerdclient.New(origin, func(ctx context.Context) (string, error) {
		token, tokenErr := source.Token()
		if tokenErr != nil {
			return "", errors.New("dev token unavailable")
		}
		return token.AccessToken, ctx.Err()
	}, objects, clock.System{}, nil)
	if err != nil {
		return err
	}
	defer client.Close()
	if err = client.RequireRecheck(ctx); err != nil {
		return err
	}
	g := &group{real: true}
	defer func() { retErr = errors.Join(retErr, g.close()) }()
	if err = g.start(ctx, n, false); err != nil {
		return err
	}
	window, err := client.Pull(ctx, n*size, (n-1)*size)
	if err != nil {
		return err
	}
	defer func() { retErr = errors.Join(retErr, window.Close(ctx)) }()
	if len(window.Units) == 0 {
		return errors.New("no dev work available")
	}
	stats, err := gpuipc.Run(ctx, window, window.Units, g.clients, limitsFor(size), clock.System{})
	fmt.Printf("dev_claimed=%d published=%d dropped=%d retired=%d wall_s=%.4f\n", len(window.Units), stats.Published, stats.Dropped, stats.Retired, stats.Elapsed.Seconds())
	if err == nil && stats.Published != len(window.Units) {
		return errors.New("incomplete dev qualification")
	}
	return err
}
