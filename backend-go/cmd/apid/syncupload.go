package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"math"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
	"google.golang.org/api/transport"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncintake"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (b *batch) openUploads(ctx context.Context) error {
	if b.mode == ModeRoutes && (os.Getenv("OMI_ENV_STAGE") != "prod" || os.Getenv("FIRESTORE_EMULATOR_HOST") != "") {
		return errors.New("the upload incumbent is production only")
	}
	if err := b.openQueue(ctx, true); err != nil {
		return err
	}
	if b.uploadObjects == nil {
		if err := b.openStaging(ctx); err != nil {
			return err
		}
	}
	if err := b.openDeletions(ctx); err != nil {
		return err
	}
	// Privacy holds a shared transaction across storage and SQL admission.
	// Use a separate pool, as workerd does, to avoid circular pool waits.
	pool, err := pgxpool.NewWithConfig(ctx, b.audioPool.Config())
	if err != nil {
		return err
	}
	b.uploadPool = pool
	if err = sessionprivacy.New(pool).Ready(ctx); err != nil {
		return err
	}
	// openQueue verified the session schema and openStaging checked the
	// shared worker namespace, object lifecycle and decoder.
	b.uploadReady = true
	return nil
}

// openDeletions reads marks from the database docs is on.
func (b *batch) openDeletions(ctx context.Context) error {
	if b.docs == nil {
		return nil
	}
	reader, err := docstore.OpenDeletionReader(ctx, b.primary)
	if err != nil {
		return errors.New("cannot open the deletion reader")
	}
	on, err := docstore.ParseDeletedTime(os.Getenv("DELETED_TIME_ENABLED"))
	if err != nil {
		return errors.Join(err, reader.Close())
	}
	if on {
		reader.WatchDeletedTime(ctx, clock.System{}, docstore.DeletedTimeEvents{Alarm: deletedTimeAlarm})
	}
	b.deletions = reader
	return nil
}

// deletedTimeAlarm writes the line that backend/deploy/monitoring/deleted-time.metric.json counts.
func deletedTimeAlarm(kind string, err error) {
	slog.Error("event=deleted_time_alarm kind="+kind, "exception_type", fmt.Sprintf("%T", err))
}

func (b *batch) closeUploads() error {
	if b.uploadPool != nil {
		b.uploadPool.Close()
	}
	if b.deletions != nil {
		return b.deletions.Close()
	}
	return nil
}

func (b *batch) openStaging(ctx context.Context) error {
	stage, err := syncStage()
	bucket, namespace := os.Getenv("GO_BATCH_SESSION_BUCKET"), os.Getenv("GO_BATCH_SESSION_NAMESPACE")
	if err != nil || bucket == "" || strings.Contains(bucket, "/") || namespace != "batch_pipeline_"+stage || opusdec.Version() == "" {
		return errors.New("sync upload requires workerd staging configuration and libopus")
	}
	client, err := gcs.NewService(ctx)
	if err != nil {
		return errors.New("cannot open sync staging bucket")
	}
	meta, _, err := transport.NewHTTPClient(ctx, option.WithScopes(gcs.DevstorageReadOnlyScope))
	if err != nil {
		return errors.New("cannot open sync bucket metadata")
	}
	if err = batchobjects.CheckStagingLifecycle(ctx, meta, client.BasePath, bucket, "batch-pipeline/"+namespace+"/session-staging/", time.Now()); err != nil {
		return errors.New("cannot confirm sync staging lifecycle")
	}
	objects := batchobjects.Store{Objects: client.Objects, Bucket: bucket, Namespace: namespace}
	b.uploadObjects = batchobjects.SessionObjects{Store: objects, Codec: crypt.New(b.secret)}
	return nil
}

func (b *batch) syncUpload() (apix.Unit, error) {
	return b.uploadUnit(clock.System{})
}

func (b *batch) uploadUnit(received clock.Clock) (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.UploadDeclaration(userstail.BYOKHeaders()), nil
	}
	intake, ports, err := b.uploadParts(received)
	if err != nil {
		return apix.Unit{}, err
	}
	return synchttp.UploadUnit(ports, intake, userstail.BYOKHeaders())
}

func (b *batch) uploadParts(received clock.Clock) (*syncintake.Store, synchttp.Ports, error) {
	stage, err := syncStage()
	if err != nil || b.uploadPool == nil || b.audioPool == nil || b.jobs == nil || b.uploadObjects == nil || b.redis == nil || b.secret == "" {
		return nil, synchttp.Ports{}, errors.New("missing upload dependencies")
	}
	secret := os.Getenv("SYNC_CONTENT_ID_SECRET")
	if secret == "" {
		secret = b.secret
	}
	store := sessionstore.New(b.audioPool, b.jobs)
	if os.Getenv("GO_BATCH_ROUTE_METRICS_ENABLED") == "true" && b.metrics != nil {
		store.RegisterRouteEvents(b.metrics)
	}
	if b.metrics != nil {
		if registerErr := store.RegisterAudioEvents(b.metrics); registerErr != nil {
			return nil, synchttp.Ports{}, errors.New("could not register session audio counters")
		}
	}
	store.Plans = &sessionstore.PlanReader{Docs: b.docs, Clock: clock.System{}}
	if b.deletions != nil {
		store.ReadDeletion = b.deletions.Deleted
	}
	protected := strings.TrimSpace(os.Getenv("GO_BATCH_SESSION_UID_ALLOWLIST"))
	if protected == "" || strings.ContainsAny(protected, ",/") || len(protected) > 256 {
		return nil, synchttp.Ports{}, errors.New("sync upload requires one protected session owner")
	}
	owners := sessionstore.ExternalOwners{Docs: b.docs, Sessions: store, Clock: clock.System{}, Stage: stage,
		ProtectedUID: protected, AccountWriterEnabled: os.Getenv("BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED") == "true"}
	batchEnabled := os.Getenv("BATCH_PIPELINE_ENABLED") == "true"
	intake := &syncintake.Store{OrdinaryOnly: b.mode == ModeRoutes,
		DiscardRetry: sessionprivacy.New(b.uploadPool).DiscardRetry,
		AllowRetry:   missingRetryGate(time.Now),
		Waits:        syncintake.NewWaitPolicy(b.redis, os.LookupEnv),
		ProtectedUID: protected, Enabled: b.uploadReady && batchEnabled && owners.AccountWriterEnabled,
		CheckRamp: sessionstore.CheckExternalRamp, IntakeOpen: sessionstore.ExternalIntakeOpen, Handback: owners.Handback,
		Enroll: func(ctx context.Context, a docstore.Live, upload synchttp.Batch) (int64, error) {
			return owners.Enroll(ctx, a, sessionstore.ExternalUpload{ContentID: upload.ContentID,
				OrdinaryWAL: upload.OrdinaryWAL(), BatchEnabled: batchEnabled, SessionReady: b.uploadReady})
		},
		Stage: stage, Docs: b.docs, Clock: clock.System{}, Receipts: uploadReceipts{store},
		Discard: sessionprivacy.New(b.uploadPool).DiscardUncommitted,
		Intake:  session.Intake{Queue: b.jobs, Store: store, Objects: b.uploadObjects},
		Fence:   sessionprivacy.New(b.uploadPool).Admit,
		Opus:    func() (syncintake.PacketDecoder, error) { return opusdec.NewOpus(16000) },
		Usage:   b.syncSpeech,
	}
	intake.AdmitsV3 = b.admitsV3(homeEnv(os.LookupEnv), homemode.NewCaches())
	if objects, ok := b.uploadObjects.(batchobjects.SessionObjects); ok {
		private := os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC")
		if private == "" {
			private = "omi-private-cloud-sync"
		}
		intake.Artifacts = syncintake.RecordArtifacts{Objects: objects.Objects, Bucket: os.Getenv("BUCKET_BATCH_PIPELINE"), Codec: objects.Codec,
			Private: private, Regional: os.Getenv("BUCKET_AUDIO_CANONICAL_REGIONAL"), Derived: os.Getenv("BUCKET_AUDIO_DERIVED")}
	}
	if err = uploadLimits(intake); err != nil {
		return nil, synchttp.Ports{}, err
	}
	marked, err := b.retryMarks()
	if err != nil {
		return nil, synchttp.Ports{}, err
	}
	metadata := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			return b.docs.FencedRead(ctx, c, c.Tenant(), fn)
		}}
	var deletedTime func(context.Context, apix.Call) bool
	if b.deletions != nil && b.mode != ModeReadOnly {
		deletedTime = func(ctx context.Context, c apix.Call) bool { return b.deletions.DeletedTimeSet(ctx, c) }
	}
	return intake, synchttp.Ports{DeletedTime: deletedTime, OrdinaryOnly: intake.OrdinaryOnly, RecordLog: func(line string) { slog.Info(line) }, RetryMarked: marked, Store: metadata, Cache: b.pollCache(stage), Clock: received, Secret: []byte(secret)}, nil
}

// retryMarks mirrors Python's counter of upload 503s by whether released phones keep
// retrying them. Builds come from a request header, so distinct ones are bounded as there.
func (b *batch) retryMarks() (func(method, outcome, client, reason string), error) {
	if b.metrics == nil {
		return func(_, _, _, _ string) {}, nil
	}
	marks := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_sync_upload_retry_mark_total",
		Help: "Temporary upload refusals by whether released phones keep retrying them after 72 hours (SCA-10562)"},
		[]string{"method", "outcome", "client", "reason"})
	if err := b.metrics.Register(marks); err != nil {
		return nil, err
	}
	var mu sync.Mutex
	seen := map[string]bool{}
	return func(method, outcome, client, reason string) {
		mu.Lock()
		if !seen[client] && len(seen) >= 128 {
			platform, _, _ := strings.Cut(client, "_")
			client = platform + "_unknown"
		} else {
			seen[client] = true
		}
		mu.Unlock()
		marks.WithLabelValues(method, outcome, client, reason).Inc()
	}, nil
}

func uploadLimits(s *syncintake.Store) error {
	env := func(name string) string { return strings.ToLower(strings.TrimSpace(os.Getenv(name))) }
	switch env("SYNC_DECODE_FAILURE_TERMINAL_REFUSAL") {
	case "false", "0", "off":
		s.RetryDecodeFailure = s.OrdinaryOnly
	}
	mode := env("SYNC_LEDGER_FENCE_MODE")
	s.Standby = mode != "" && mode != "active" && mode != "legacy"
	if _, set := os.LookupEnv("SYNC_BACKFILL_ENABLED"); set {
		s.BackfillPaused = env("SYNC_BACKFILL_ENABLED") != "true"
	}
	s.FairUse = env("FAIR_USE_ENABLED") == "true" && env("FAIR_USE_KILL_SWITCH") != "true"
	hours := func(name string, def float64) (time.Duration, error) {
		if raw := env(name); raw != "" {
			v, err := strconv.ParseFloat(raw, 64)
			if err != nil || math.IsNaN(v) || v < 0 || v > 1e5 {
				return 0, errors.New("invalid sync hours limit")
			}
			def = v
		}
		return time.Duration(def * float64(time.Hour)), nil
	}
	var err error
	if s.DailyLimit, err = hours("MAX_DAILY_AUDIO_HOURS", 30); err != nil {
		return err
	}
	switch env("UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED") {
	case "1", "on", "yes", "true":
		s.BackfillLimit, err = hours("UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS", 24)
		if err != nil || s.BackfillLimit <= 0 {
			return errors.New("invalid backfill cap")
		}
	}
	s.Exempt = map[string]bool{}
	for uid := range strings.SplitSeq(os.Getenv("FAIR_USE_EXEMPT_UIDS"), ",") {
		if uid != "" {
			s.Exempt[uid] = true
		}
	}
	if s.Metered, err = speechLimits("", [3]int64{7200000, 28800000, 36000000}); err != nil {
		return err
	}
	s.Unlimited, err = speechLimits("_UNLIMITED", [3]int64{14400000, 57600000, 72000000})
	return err
}

// Defaults mirror the metered and unlimited transcription profiles in the plan catalog.
func speechLimits(suffix string, caps [3]int64) (syncintake.Speech, error) {
	for i, name := range []string{"FAIR_USE_DAILY_SPEECH_MS", "FAIR_USE_3DAY_SPEECH_MS", "FAIR_USE_WEEKLY_SPEECH_MS"} {
		if raw := os.Getenv(name + suffix); raw != "" {
			v, err := strconv.ParseInt(raw, 10, 64)
			if err != nil || v < 0 {
				return syncintake.Speech{}, errors.New("invalid sync speech limit")
			}
			caps[i] = v
		}
	}
	return syncintake.Speech{Day: caps[0], ThreeDays: caps[1], Week: caps[2]}, nil
}

func (b *batch) syncSpeech(ctx context.Context, a docstore.Live, now time.Time) (syncintake.Speech, error) {
	const sum = `local total={0,0,0}
for i=1,5,2 do
 local fields=redis.call('ZRANGEBYSCORE',KEYS[i],ARGV[3],'+inf','WITHSCORES')
 for j=1,#fields,2 do
  local ms=tonumber(redis.call('HGET',KEYS[i+1],fields[j]) or '0')
  for k=1,3 do
   if tonumber(fields[j+1])>=tonumber(ARGV[k]) then total[k]=total[k]+ms end
  end
 end
end
return total`
	cutoff := func(hours int) string { return strconv.FormatInt(now.Add(-time.Duration(hours)*time.Hour).Unix(), 10) }
	uid := a.Tenant()
	v, err := b.redis.Do(ctx, "EVAL", sum, "6", "fair_use:v2:speech:realtime:"+uid, "fair_use:v2:bucket:realtime:"+uid,
		"fair_use:v2:speech:sync_fresh:"+uid, "fair_use:v2:bucket:sync_fresh:"+uid, "fair_use:speech:"+uid, "fair_use:bucket:"+uid,
		cutoff(24), cutoff(72), cutoff(168))
	if err != nil || len(v.Items) != 3 {
		return syncintake.Speech{}, errors.New("sync speech meter unavailable")
	}
	return syncintake.Speech{Day: v.Items[0].Int, ThreeDays: v.Items[1].Int, Week: v.Items[2].Int}, nil
}

// admitsV3 is the verdict Python's edge sends workerd with an upload. As there, an
// unreadable marker keeps the capture legacy and an unknown holdout admits it.
func (b *batch) admitsV3(env func(string) (string, bool), caches *homemode.Caches) func(context.Context, docstore.Live) bool {
	return func(ctx context.Context, a docstore.Live) bool {
		exists := func(key string) (bool, error) { return homemode.RedisExists(b.redis)(ctx, key) }
		cohorts := func() (map[string]any, bool, error) {
			var fields map[string]any
			var found bool
			err := b.docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) (e error) {
				fields = nil
				found, e = tx.RolloutCohorts(&fields)
				return e
			})
			return fields, found, err
		}
		admitted, faults := homemode.AdmitsNew(a.Tenant(), time.Now(), env, caches, exists, cohorts)
		for _, fault := range faults {
			slog.WarnContext(ctx, "sync upload v3 admission degraded", "reason", string(fault))
		}
		return admitted
	}
}

type uploadReceipts struct{ *sessionstore.Store }

func (r uploadReceipts) Projection(ctx context.Context, a queue.Admitting, id string) (synchttp.Status, error) {
	u, err := r.Status(ctx, a, id)
	return uploadStatus(u), err
}
