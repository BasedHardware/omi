package main

import (
	"context"
	"os"
	"strings"
	"sync"
	"time"

	"cloud.google.com/go/compute/metadata"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) speakers() (apix.Unit, error) {
	clk := clock.System{}
	store := speakerstore.New(b.docs, true)
	store.PrepareTitles = conversationviews.PrepareTitles
	if b.flags != nil {
		flags := b.flags
		gate := syncreceipts.Gate{Snapshot: flags.Snapshot}
		store.FreeHistory = func(ctx context.Context, call apix.Call) (string, bool) {
			return gate.FreshPayload(ctx, call, historygate.Key, historygate.MaxFlagAge)
		}
	}
	store.Visible = func(row map[string]any, now time.Time) (bool, error) {
		return rowvisible.Visible(row, readmodel.Visibility{Now: now})
	}
	profile, err := b.speechProfile()
	if err != nil {
		return apix.Unit{}, err
	}
	return speakers.Mounted(store, profile, clk), nil
}

// The shared-link unit also boots in read-only deployments. Resolve GCS
// only when a person response actually requests signed samples.
func (b *batch) bindPeople(s *usercontentstore.Store) {
	s.PersonView = speakerstore.ReadPerson
	s.RecapMaxDocuments = listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS"))
	s.RecapReadBudget = requestListBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT"))
	codec := crypt.New(b.secret)
	s.DisableLearningRefs = usercontentstore.LearningRefsDisabled(os.Getenv("DAILY_RECAP_LEARNING_REFS_ENABLED"))
	s.LegacyLearning = (&memorystore.Product{Codec: codec}).RecapLearning
	s.PrepareSpeech = conversationviews.New(b.docs, codec).WithList(conversationviews.ListConfig{}, clock.System{}, nil).PrepareSpeech
	profile := lazyProfile(b.speechProfile)
	s.SampleURLs = func(ctx context.Context, c apix.Call, paths []string) ([]string, error) {
		p, err := profile()
		if err != nil {
			return nil, err
		}
		return p.SampleURLs(ctx, c, paths)
	}
}

func (b *batch) speechProfile() (*speakerstore.Profile, error) {
	var objects speakerstore.Objects
	if b.docs != nil {
		if bucket := strings.TrimSpace(os.Getenv("BUCKET_SPEECH_PROFILES")); bucket != "" {
			ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			gcs, err := storage.NewService(ctx)
			if err != nil {
				return nil, err
			}
			iam, err := iamcredentials.NewService(ctx)
			if err != nil {
				return nil, err
			}
			email, err := metadata.EmailWithContext(ctx, "default")
			if err != nil {
				return nil, err
			}
			objects = speakerstore.GCSObjects{Storage: gcs, IAM: iam, Bucket: bucket, SignerEmail: email, Clock: clock.System{}}
		}
	}
	return speakerstore.NewProfile(objects, b.redis), nil
}

func lazyProfile(open func() (*speakerstore.Profile, error)) func() (*speakerstore.Profile, error) {
	var mu sync.Mutex
	var profile *speakerstore.Profile
	return func() (*speakerstore.Profile, error) {
		mu.Lock()
		defer mu.Unlock()
		if profile == nil {
			p, err := open()
			if err != nil {
				return nil, err
			}
			profile = p
		}
		return profile, nil
	}
}
