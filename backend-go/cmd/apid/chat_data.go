package main

import (
	"context"
	"os"
	"strings"
	"time"

	"cloud.google.com/go/compute/metadata"
	"github.com/google/uuid"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/identitytoolkit/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) chatData() (apix.Unit, error) {
	thumbs, err := b.chatThumbnails()
	if err != nil {
		return apix.Unit{}, err
	}
	codec := crypt.New(b.secret)
	store := chatsessionstore.New(b.docs, clock.System{}, uuid.NewString, &codec).WithThumbnails(thumbs).WithDeviceResults(b.redis)
	if b.metrics != nil && b.mode != ModeReadOnly {
		if err = store.RegisterChatMetrics(b.metrics); err != nil {
			return apix.Unit{}, err
		}
	}
	project := os.Getenv("FIRESTORE_PROJECT")
	var directory *identitytoolkit.Service
	if b.docs != nil && b.mode != ModeReadOnly && os.Getenv("FIRESTORE_EMULATOR_HOST") == "" {
		directory, err = identitytoolkit.NewService(context.Background())
		if err != nil {
			return apix.Unit{}, err
		}
	}
	if b.flags != nil {
		reviewers := os.Getenv("MARKETPLACE_APP_REVIEWERS")
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		store.HistoryPayload = func(ctx context.Context, c apix.Call) string {
			for reviewer := range strings.SplitSeq(reviewers, ",") {
				if strings.TrimSpace(reviewer) == strings.TrimSpace(c.Tenant()) {
					return ""
				}
			}
			payload, on := gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
			if !on {
				return ""
			}
			return payload
		}
		store.HistoryHidden = conversationviews.ChatHistoryHidden
	}
	store.WithSharing(os.Getenv("OMI_SHARE_BASE_URL"), project, directory)
	return chatsessions.Mobile(store, store, store), nil
}

func (b *batch) chatThumbnails() (*chatsessionstore.Thumbnails, error) {
	thumbs := &chatsessionstore.Thumbnails{Bucket: strings.TrimSpace(os.Getenv("BUCKET_CHAT_FILES"))}
	if b.redis != nil {
		thumbs.Cache = chatsessionstore.RedisURLCache{Redis: b.redis}
	}
	if thumbs.Bucket == "" || b.docs == nil || os.Getenv("FIRESTORE_EMULATOR_HOST") != "" {
		return thumbs, nil
	}
	iam, err := iamcredentials.NewService(context.Background())
	if err != nil {
		return nil, err
	}
	thumbs.Sign = func(ctx context.Context, bucket, path string) (string, error) {
		email, err := metadata.EmailWithContext(ctx, "default")
		if err != nil {
			return "", err
		}
		return signChatThumbnail(ctx, iam, email, bucket, path)
	}
	return thumbs, nil
}

func signChatThumbnail(ctx context.Context, iam *iamcredentials.Service, email, bucket, path string) (string, error) {
	objects := speakerstore.GCSObjects{IAM: iam, SignerEmail: email, Bucket: bucket, Clock: clock.System{}}
	return objects.SignGET(ctx, path, 6*24*time.Hour)
}
