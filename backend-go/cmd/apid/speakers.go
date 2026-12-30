package main

import (
	"context"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"cloud.google.com/go/compute/metadata"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/speakerpicker"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) registerSampleCounter() {
	b.sampleSkipped = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_apid_person_samples_skipped_total",
		Help: "Stored samples omitted because their paths could not be attributed to the listed person.",
	})
	b.metrics.MustRegister(b.sampleSkipped)
}

func (b *batch) speakers() (apix.Unit, error) {
	clk := clock.System{}
	store := b.speakerMetadata()
	store.CheckGate = usercontentstore.CheckDestructiveGate
	store.StageConversation = conversations.StageSyncBind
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
	s.ProjectLearning = b.speakerMetadata().ProjectLearning
	codec := crypt.New(b.secret)
	s.DisableLearningRefs = usercontentstore.LearningRefsDisabled(os.Getenv("DAILY_RECAP_LEARNING_REFS_ENABLED"))
	s.LegacyLearning = (&memorystore.Product{Codec: codec}).RecapLearning
	s.PrepareSpeech = conversationviews.New(b.docs, codec).WithList(conversationviews.ListConfig{}, clock.System{}, nil).PrepareSpeech
	profile := lazyProfile(b.speechProfile)
	s.SampleURLs = func(ctx context.Context, c apix.Call, id string, paths []string) ([]string, error) {
		p, err := profile()
		if err != nil {
			return nil, err
		}
		return p.SampleURLs(ctx, c, id, paths)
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
	profile := speakerstore.NewProfile(objects, b.redis)
	if b.sampleSkipped != nil {
		profile.SampleSkipped = b.sampleSkipped.Inc
	}
	return profile, nil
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

func (b *batch) speakerTail() (apix.Unit, error) {
	history := b.speakerMetadata()
	history.CheckGate = usercontentstore.CheckDestructiveGate
	history.StageConversation = conversations.StageSyncBind
	history.Visible = func(row map[string]any, now time.Time) (bool, error) {
		return rowvisible.Visible(row, readmodel.Visibility{Now: now})
	}
	history.EmbeddingBucket = os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC")
	history.EmbeddingStorage = sync.OnceValues(func() (*storage.Service, error) {
		return storage.NewService(context.Background())
	})
	history.MatchThreshold = .5
	if raw := os.Getenv("CONVERSATION_SPEAKER_VOICE_MATCH_THRESHOLD"); raw != "" {
		v, err := strconv.ParseFloat(raw, 64)
		if err != nil {
			return apix.Unit{}, err
		}
		history.MatchThreshold = v
	}
	store := &speakerstailstore.Store{
		ObserveDamage: b.observeDamage,
		Docs:          b.docs, Clock: history.Clock, Codec: history.Codec, Reveal: history.Reveal,
		CheckGate: history.CheckGate, StageConversation: history.StageConversation,
		History: history.VoiceMatches, Scrub: history.ScrubTranscript,
	}
	speakerpicker.Bind(store, os.Getenv)
	if b.flags != nil {
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		store.HistoryRule = func(ctx context.Context, c apix.Call) string {
			rule, on := gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
			if !on {
				return ""
			}
			return rule
		}
	}
	return speakerstail.Mounted(store), nil
}

func (b *batch) speakerMetadata() *speakerstore.Store {
	store := speakerstore.New(b.docs, true)
	store.Clock = clock.System{}
	store.Codec = crypt.New(b.secret)
	store.Reveal = storedcodec.RevealJSON
	switch strings.ToLower(os.Getenv("SPEAKER_AUTO_ENROLL_ENABLED")) {
	case "false", "no", "off", "0":
		store.DisableAutoEnroll = true
	}
	return store
}
