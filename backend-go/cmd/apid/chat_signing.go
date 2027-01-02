package main

import (
	"context"
	"errors"
	"regexp"
	"strings"

	"google.golang.org/api/iamcredentials/v1"
)

// chatSigning is the desktop chat unit's thumbnail signer. An empty SignerEmail means apid does
// not sign. apid's identity needs iam.serviceAccounts.signBlob on SignerEmail, and SignerEmail
// needs storage.objects.get on Bucket, or the URLs it signs (and shares with Python through
// Redis) open nothing.
type chatSigning struct{ Bucket, SignerEmail string }

var serviceAccountEmail = regexp.MustCompile(`^[a-z0-9-]+@[a-z0-9.-]+\.gserviceaccount\.com$`)

// chatSigningConfig refuses a signer that is not a service account or has no bucket. The bucket
// alone is complete: it serves thumbnails from Python's URL cache.
func chatSigningConfig(getenv func(string) string) (chatSigning, error) {
	cfg := chatSigning{
		Bucket:      strings.TrimSpace(getenv("BUCKET_CHAT_FILES")),
		SignerEmail: strings.TrimSpace(getenv("CHAT_THUMBNAIL_SIGNER_EMAIL")),
	}
	if cfg.SignerEmail == "" {
		return cfg, nil
	}
	if !serviceAccountEmail.MatchString(cfg.SignerEmail) {
		return chatSigning{}, errors.New("CHAT_THUMBNAIL_SIGNER_EMAIL must be a service account")
	}
	if cfg.Bucket == "" {
		return chatSigning{}, errors.New("CHAT_THUMBNAIL_SIGNER_EMAIL requires BUCKET_CHAT_FILES")
	}
	return cfg, nil
}

// chatSigner opens the IAM client, so only a configured signer calls it.
func (b *batch) chatSigner(cfg chatSigning) (func(ctx context.Context, bucket, path string) (string, error), error) {
	iam, err := iamcredentials.NewService(context.Background(), b.iamOptions...)
	if err != nil {
		return nil, err
	}
	return func(ctx context.Context, bucket, path string) (string, error) {
		return signChatThumbnail(ctx, iam, cfg.SignerEmail, bucket, path)
	}, nil
}
