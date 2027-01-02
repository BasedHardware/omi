package main

import (
	"context"
	"errors"
	"regexp"
	"strings"

	"google.golang.org/api/iamcredentials/v1"
)

// chatSigning is the desktop chat unit's thumbnail signer. It is off unless
// CHAT_THUMBNAIL_SIGNING_ENABLED is "true": apid's identity needs
// iam.serviceAccounts.signBlob on SignerEmail, and SignerEmail needs storage.objects.get on
// Bucket, or the URLs it signs (and shares with Python through Redis) open nothing.
type chatSigning struct {
	Enabled             bool
	Bucket, SignerEmail string
}

var serviceAccountEmail = regexp.MustCompile(`^[a-z0-9-]+@[a-z0-9.-]+\.gserviceaccount\.com$`)

// chatSigningConfig refuses a half-configured signer, so a typo cannot leave it silently off.
// The bucket alone is not half of one: it serves thumbnails from Python's URL cache.
func chatSigningConfig(getenv func(string) string) (chatSigning, error) {
	cfg := chatSigning{
		Bucket:      strings.TrimSpace(getenv("BUCKET_CHAT_FILES")),
		SignerEmail: strings.TrimSpace(getenv("CHAT_THUMBNAIL_SIGNER_EMAIL")),
	}
	switch getenv("CHAT_THUMBNAIL_SIGNING_ENABLED") {
	case "", "false":
		if cfg.SignerEmail != "" {
			return chatSigning{}, errors.New("CHAT_THUMBNAIL_SIGNER_EMAIL requires CHAT_THUMBNAIL_SIGNING_ENABLED=true")
		}
		return cfg, nil
	case "true":
	default:
		return chatSigning{}, errors.New("CHAT_THUMBNAIL_SIGNING_ENABLED must be true or false")
	}
	if cfg.Bucket == "" {
		return chatSigning{}, errors.New("CHAT_THUMBNAIL_SIGNING_ENABLED requires BUCKET_CHAT_FILES")
	}
	if !serviceAccountEmail.MatchString(cfg.SignerEmail) {
		return chatSigning{}, errors.New("CHAT_THUMBNAIL_SIGNING_ENABLED requires a service account in CHAT_THUMBNAIL_SIGNER_EMAIL")
	}
	cfg.Enabled = true
	return cfg, nil
}

// chatSigner opens the IAM client, so only an enabled signer calls it.
func (b *batch) chatSigner(cfg chatSigning) (func(ctx context.Context, bucket, path string) (string, error), error) {
	iam, err := iamcredentials.NewService(context.Background(), b.iamOptions...)
	if err != nil {
		return nil, err
	}
	return func(ctx context.Context, bucket, path string) (string, error) {
		return signChatThumbnail(ctx, iam, cfg.SignerEmail, bucket, path)
	}, nil
}
