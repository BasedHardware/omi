package main

import (
	"context"
	"errors"
	"net/http"
	"os"
	"strings"
	"time"

	"cloud.google.com/go/compute/metadata"
	"golang.org/x/oauth2/google"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gcsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Only a full server with an attached service identity can serve owner images.
func (b *batch) ownerImages(s screenframestore.Store) (string, *screenframestore.Approved, error) {
	bucket := strings.TrimSpace(os.Getenv("BUCKET_SCREEN_FRAMES"))
	if bucket == "" || b.docs == nil || b.mode != ModeFull {
		return "", nil, nil
	}
	if b.redis == nil {
		return "", nil, errors.New("screen frames require Redis")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	email, err := metadata.EmailWithContext(ctx, "default")
	if err != nil {
		return "", nil, err
	}
	tokens := google.ComputeTokenSource("default", "https://www.googleapis.com/auth/cloud-platform")
	token := func(ctx context.Context) (string, error) {
		if canceled := ctx.Err(); canceled != nil {
			return "", canceled
		}
		t, mintErr := tokens.Token()
		if mintErr != nil {
			return "", mintErr
		}
		return t.AccessToken, ctx.Err()
	}
	storage := cloudhttp.Config{BaseURL: "https://storage.googleapis.com", HTTP: http.DefaultClient, Timeout: 5 * time.Second}
	iam := storage
	iam.BaseURL = "https://iamcredentials.googleapis.com"
	cfg := gcsstore.Config{Endpoint: storage, Token: token, Clock: s.Clock, Bucket: bucket, Email: email}
	blobs, err := gcsstore.NewWithIAM(cfg, iam)
	if err != nil {
		return "", nil, err
	}
	remove := func(ctx context.Context, target, path string) error {
		if target == bucket {
			return blobs.DeleteObject(ctx, path)
		}
		other := cfg
		other.Bucket = target
		foreign, openErr := gcsstore.NewWithIAM(other, iam)
		if openErr != nil {
			return openErr
		}
		return foreign.DeleteObject(ctx, path)
	}
	return bucket, &screenframestore.Approved{SignURL: blobs.SignGET, Remove: remove, Cache: b.redis, Clock: s.Clock}, nil
}
