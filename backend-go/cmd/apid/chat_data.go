package main

import (
	"cmp"
	"context"
	"os"
	"strings"
	"time"

	"cloud.google.com/go/compute/metadata"
	"github.com/google/uuid"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/identitytoolkit/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

func (b *batch) chatData() (apix.Unit, error) {
	thumbs, err := b.chatThumbnails()
	if err != nil {
		return apix.Unit{}, err
	}
	codec := crypt.New(b.secret)
	store := chatsessionstore.New(b.docs, clock.System{}, uuid.NewString, &codec).WithThumbnails(thumbs).WithDeviceResults(b.redis)
	if b.metrics != nil {
		if err = store.RegisterChatMetrics(b.metrics); err != nil {
			return apix.Unit{}, err
		}
	}
	project := os.Getenv("FIRESTORE_PROJECT")
	var directory *identitytoolkit.Service
	if b.docs != nil && b.mode == ModeFull && os.Getenv("FIRESTORE_EMULATOR_HOST") == "" {
		directory, err = identitytoolkit.NewService(context.Background())
		if err != nil {
			return apix.Unit{}, err
		}
		if err := b.bindChatFeedback(store); err != nil {
			return apix.Unit{}, err
		}
	}
	store.WithSharing(os.Getenv("OMI_SHARE_BASE_URL"), project, directory)
	return chatsessions.Mobile(store, store, store), nil
}

func (b *batch) chatFiles(s *chatsessionstore.Store) error {
	if b.mode != ModeFull || b.docs == nil || os.Getenv("FIRESTORE_EMULATOR_HOST") != "" {
		return nil
	}
	base := os.Getenv("OPENAI_BASE_URL")
	if base == "" {
		base = "https://api.openai.com/v1"
	}
	client, err := httpx.New(base, 0, 30*time.Second, clock.System{})
	if err != nil {
		return err
	}
	b.chatClients = append(b.chatClients, client)
	s.WithFileCleanup(client, os.Getenv("OPENAI_API_KEY"))
	return nil
}

func (b *batch) closeChatClients() {
	for _, client := range b.chatClients {
		client.Close()
	}
}

func (b *batch) chatThumbnails() (*chatsessionstore.Thumbnails, error) {
	thumbs := &chatsessionstore.Thumbnails{Bucket: strings.TrimSpace(os.Getenv("BUCKET_CHAT_FILES"))}
	if b.redis != nil {
		thumbs.Cache = chatsessionstore.RedisURLCache{Redis: b.redis}
	}
	if thumbs.Bucket == "" || b.docs == nil || b.mode != ModeFull || os.Getenv("FIRESTORE_EMULATOR_HOST") != "" {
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

func (b *batch) bindChatFeedback(store *chatsessionstore.Store) error {
	key := cmp.Or(os.Getenv("LANGSMITH_API_KEY"), os.Getenv("LANGCHAIN_API_KEY"))
	if key == "" || key == "lsv2_pt_REPLACE_WITH_YOUR_KEY" {
		return nil
	}
	endpoint := cmp.Or(os.Getenv("LANGSMITH_ENDPOINT"), os.Getenv("LANGCHAIN_ENDPOINT"), "https://api.smith.langchain.com")
	client, err := httpx.New(endpoint, 0, 10*time.Second, clock.System{})
	if err != nil {
		return err
	}
	b.chatClients = append(b.chatClients, client)
	store.WithLangSmith(client, key)
	return nil
}
