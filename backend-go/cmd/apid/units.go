package main

import (
	"context"
	"crypto/rand"
	"log/slog"
	"os"
	"slices"
	"strings"

	identity "google.golang.org/api/identitytoolkit/v1"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/inboxwire"
	"github.com/BasedHardware/omi/backend-go/cmd/internal/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/authsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/dreamcohortstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/insightstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pipelinehttpstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	authrules "github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/dreamcohort"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"

	"github.com/google/uuid"
	"github.com/prometheus/client_golang/prometheus"
)

type constructor func(*batch) (apix.Unit, error)

// A zero batch declares routes without clients, environment or listeners.
// Only bindings returned by the selected live constructor can be served.
func declaration(build constructor) apix.Unit {
	u, err := build(&batch{})
	if err != nil {
		panic(err)
	}
	for i := range u.Routes {
		applyManifestPolicy(&u.Routes[i])
		u.Routes[i].Handle = nil
		u.Routes[i].Verify = nil
	}
	return u
}

func reads(build constructor) UnitDescriptor { return readUnit(declaration(build), build) }

func full(build constructor) UnitDescriptor {
	d := reads(build)
	d.Mode = ModeFull
	return d
}

// Mixed units opt in explicitly. Filter both the inventory and live bindings,
// then let MountReadOnly recheck the selected declaration before installation.
func mixed(build constructor, cached ...string) UnitDescriptor {
	d := full(build)
	approvals := readUnit(d.Declaration, build, cached...)
	project := func(u apix.Unit) apix.Unit {
		u.Routes = slices.DeleteFunc(slices.Clone(u.Routes), func(r apix.Route) bool { return !approvals.readOnly(r) })
		return u
	}
	read := readUnit(project(d.Declaration), func(b *batch) (apix.Unit, error) {
		u, err := build(b)
		return project(u), err
	}, cached...)
	// Only goal writes invalidate task caches and only task resolution uses Redis.
	if read.Declaration.Name == "goals" || read.Declaration.Name == "staged-tasks" {
		read.needsRedis = false
	}
	d.Reads = &read
	return d
}

func newID() (string, error) { return rand.Text(), nil }

func (b *batch) entitlements() (apix.Unit, error) {
	return entitlements.Unit(entitlements.Ports{Store: entitlementstore.NewUsage(b.docs), Clock: clock.System{}}), nil
}

func (b *batch) importJobs() (apix.Unit, error) {
	return integrationstail.JobUnit(integrationstailstore.Store{Docs: b.docs}), nil
}

func (b *batch) integrations() (apix.Unit, error) {
	if b.docs == nil {
		return integrations.UserUnit(integrations.Handlers{}), nil
	}
	store, err := integrationsstore.New(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	return integrations.UserUnit(integrationsstore.UserHandlers(store, clock.System{}, os.LookupEnv)), nil
}

func (b *batch) memories() (apix.Unit, error) { return memories.Unit(memorystore.New(b.docs)), nil }

func (b *batch) review() (apix.Unit, error) {
	c := clock.System{}
	enabled := strings.EqualFold(strings.TrimSpace(os.Getenv("REVIEW_SURFACE_MODE")), "on")
	spaces := strings.EqualFold(os.Getenv("SPACES_SYNC_API_ENABLED"), "true")
	loops := review.OpenLoopsEnabled(os.Getenv("OPEN_LOOPS_ENABLED"))
	reader := reviewwire.Reader(b.docs, c, b.secret, listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS")), listReadBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")))
	u := review.Unit(reader, enabled, loops)
	changes := review.ChangesUnit(reviewstore.NewChanges(b.docs, c, b.secret, reviewstore.DreamAudience{}), reviewstore.NewSpaces(nil, nil, c), enabled, spaces)
	u.Routes = append(u.Routes, changes.Routes...)
	u.Reasons = review.Reasons()
	return u, nil
}

func (b *batch) chats() (apix.Unit, error) {
	codec := crypt.New(b.secret)
	thumbs, err := b.chatThumbnails()
	if err != nil {
		return apix.Unit{}, err
	}
	if b.metrics != nil {
		refused := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_chat_thumbnail_unsigned_total",
			Help: "Chat history pages apid refused (503) holding a thumbnail Python's signed URL cache could not answer."})
		if err := b.metrics.Register(refused); err != nil {
			return apix.Unit{}, err
		}
		thumbs.Refused = refused.Inc
	}
	s := chatsessionstore.New(b.docs, clock.System{}, uuid.NewString, &codec).WithThumbnails(thumbs).WithChannels(os.LookupEnv)
	if err := b.chatFiles(s); err != nil {
		return apix.Unit{}, err
	}
	return chatsessions.Unit(s, s), nil
}

func (b *batch) conversations() (apix.Unit, error) {
	if b.metrics != nil && b.conversationReads == nil {
		m, err := conversationviews.NewReadMetrics(b.metrics)
		if err != nil {
			return apix.Unit{}, err
		}
		b.conversationReads = m
	}
	list := b.historyConfig()
	if b.flags != nil {
		list.ExperimentEnabled = (syncreceipts.Gate{Snapshot: b.flags.Snapshot}).Enabled
	}
	list.Redis = homemode.RedisExists(b.redis)
	views := conversationviews.New(b.docs, crypt.New(b.secret)).WithBatchStage(strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE"))), slog.Default()).
		WithList(list, clock.System{}, b.conversationReads)
	return conversations.Unit(views, clock.System{}), nil
}

// taskPresence serves the one pure-read route of pipelinehttp. Presence reads the document
// store and, when Redis is configured, Python's 15-second result cache; it needs no clock or
// cursor key.
func (b *batch) taskPresence() (apix.Unit, error) {
	u := pipelinehttp.Unit(pipelinehttp.Ports{Store: pipelinehttpstore.Store{DB: b.docs, Redis: b.redis}})
	u.Name = "task-presence"
	u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool { return r.Pattern != "/v1/conversations/task-presence" })
	return u, nil
}

func (b *batch) folders() (apix.Unit, error) {
	s := folderstore.New(b.docs, func() (string, error) { return uuid.NewString(), nil })
	views := conversationviews.New(b.docs, crypt.New(b.secret)).WithList(b.conversationList, clock.System{}, nil)
	return folders.Unit(folders.Ports{Folders: s, Membership: s, Views: views, Clock: clock.System{}}), nil
}

func (b *batch) itemStore() *actionitemstore.Store {
	return actionitemstore.New(b.docs, b.redis, b.jobs, clock.System{}, actionitemstore.Config{})
}

func (b *batch) goals() (apix.Unit, error) {
	store := goalstore.New(b.docs, clock.System{}, uuid.NewString, b.itemStore().Invalidator())
	store.Lists = b.redis
	return goals.Unit(store)
}

func (b *batch) insights() (apix.Unit, error) {
	return insights.Unit(insightstore.New(b.docs, clock.System{}, uuid.NewString, b.cursorKey, b.cursorTTL)), nil
}

func (b *batch) tasks() (apix.Unit, error) {
	c := clock.System{}
	u, err := stagedtasks.Unit(stagedtaskstore.New(b.docs), c)
	// Route-scoped serving wires no resolution, so a listed staged-tasks route fails the
	// binding check at boot rather than serving without it.
	if err != nil || b.mode == ModeReadOnly || b.mode == ModeRoutes {
		return u, err
	}
	if b.mode == 0 {
		return stagedtasks.WithResolution(u, &stagedtaskstore.ResolutionStore{})
	}
	s, err := stagedtaskstore.NewResolution(b.docs, b.redis, c)
	if err != nil {
		return apix.Unit{}, err
	}
	return stagedtasks.WithResolution(u, s)
}

func (b *batch) userMigration() (apix.Unit, error) {
	if b.docs == nil {
		return userstail.MigrationUnit(nil), nil
	}
	if err := crypt.Check(b.secret); err != nil {
		return apix.Unit{}, err
	}
	store := userstailstore.Store{Docs: b.docs, Codec: crypt.New(b.secret)}
	return userstail.MigrationUnit(userstailstore.BatchMigration{Store: store}), nil
}

func (b *batch) userAudio() (apix.Unit, error) {
	store := sessionstore.New(b.audioPool, b.jobs)
	store.Plans = &sessionstore.PlanReader{Docs: b.docs, Clock: clock.System{}}
	return userstail.AudioUnit(store), nil
}

func (b *batch) users() (apix.Unit, error) {
	return users.Unit(users.Ports{Store: userstore.New(b.docs, b.redis, "1", slog.Default()), Clock: clock.System{}}), nil
}

func (b *batch) notifications() (apix.Unit, error) {
	s := usernotificationstore.New(b.docs)
	return usernotifications.Unit(s, s, usernotificationstore.NewActivity(s, b.redis, clock.System{}, slog.Default())), nil
}

func (b *batch) content() (apix.Unit, error) {
	c := clock.System{}
	s := usercontentstore.New(b.docs, b.redis, c, nil)
	u := usercontent.Unit(usercontent.Ports{Ratings: s, Usage: s, Recaps: s, Profiles: s, People: s}, c)
	extra := usercontentstore.NewSliceB(s, usercontentstore.SliceBConfig{})
	v := usercontent.SliceBUnit(extra, extra)
	u.Routes = append(u.Routes, v.Routes...)
	for _, reason := range v.Reasons {
		if !slices.Contains(u.Reasons, reason) {
			u.Reasons = append(u.Reasons, reason)
		}
	}
	return u, nil
}

func (b *batch) historyConfig() conversationviews.ListConfig {
	list := b.conversationList
	if b.flags != nil {
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		list.FreeHistory = func(ctx context.Context, call apix.Call) (string, bool) {
			return gate.FreshPayload(ctx, call, historygate.Key, historygate.MaxFlagAge)
		}
	}
	return list
}

func (b *batch) workstreams() (apix.Unit, error) {
	c := clock.System{}
	s := workstreamstore.New(b.docs, c, newID)
	return workstreams.Unit(workstreams.Ports{
		Focus:       s,
		Attention:   s.WithAttention(workstreamstore.AttentionConfig{ExpireNonRetryable: !strings.EqualFold(strings.TrimSpace(os.Getenv("PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED")), "false")}),
		Events:      s,
		Checkpoints: s,
		Artifacts:   s,
		Workstreams: s,
		Association: darkProviders{},
	}, c), nil
}

func (b *batch) actionItems() (apix.Unit, error) {
	c := clock.System{}
	s := b.itemStore()
	var directory actionitems.Directory = darkProviders{}
	host, project := os.Getenv("FIREBASE_AUTH_EMULATOR_HOST"), os.Getenv("FIRESTORE_PROJECT")
	if b.mode == ModeFull && loopback(host, false) && demoProject.MatchString(project) {
		accounts, err := identity.NewService(context.Background(), option.WithoutAuthentication(), option.WithEndpoint("http://"+host+"/identitytoolkit.googleapis.com/"))
		if err != nil {
			return apix.Unit{}, err
		}
		directory = actionitemstore.Directory{Store: s, Accounts: accounts, Project: project}
	}
	return actionitems.Unit(actionitems.Ports{
		Reader:        s,
		Conversations: s,
		Writer:        s,
		Cache:         s,
		Shares:        s,
		Search:        b,
		Directory:     directory,
		Throttle:      b,
		Links:         darkProviders{},
	}, actionitems.Config{
		Clock:            c,
		ShareBaseURL:     actionitems.DefaultShareBaseURL,
		ListBudget:       actionitems.DefaultListBudget,
		ListMaxDocuments: actionitems.DefaultListMaxDocuments,
	})
}

func (b *batch) telemetry() (apix.Unit, error) {
	c := clock.System{}
	s, err := telemetrystore.New(b.docs, c)
	if err != nil {
		return apix.Unit{}, err
	}
	m := &telemetrystore.Metrics{}
	if b.metrics != nil {
		registry, _, e := telemetry.FleetContract()
		if e != nil {
			return apix.Unit{}, e
		}
		m, err = telemetrystore.NewMetrics(b.metrics, registry)
		if err != nil {
			return apix.Unit{}, err
		}
	}
	events, err := telemetrystore.NewProductEvents(nil, m)
	if err != nil {
		return apix.Unit{}, err
	}
	activity := usernotificationstore.NewActivity(usernotificationstore.New(b.docs), b.redis, c, slog.Default())
	return telemetry.Unit(telemetry.Ports{
		Batches:           s,
		Aggregates:        s,
		Operations:        s,
		FleetLimiter:      telemetrystore.NewLimiter(b.redis),
		Metrics:           m,
		Feedback:          s,
		FeedbackActivity:  telemetrystore.NewFeedbackActivity(activity),
		ProductEvents:     events,
		CSAT:              s,
		Preferences:       s,
		Announcements:     s,
		AnnouncementAdmin: s,
		Notices:           telemetrystore.NoNotices{},
	}, telemetry.Config{
		UnsubscribeKey: b.unsubscribe,
	}, c)
}

func (b *batch) sessions() (apix.Unit, error) {
	schemes := authrules.DefaultSchemes()
	s, err := authsessionstore.New(b.redis, schemes)
	if err != nil {
		return apix.Unit{}, err
	}
	off := darkProviders{}
	return authsession.Unit(authsession.Ports{
		Store:     s,
		Providers: off,
		Identity:  off,
		Minter:    off,
		Referrals: authsession.NoReferrals{},
		IDs:       authsessionstore.IDs{},
		Clock:     clock.System{},
		Schemes:   schemes,
	}), nil
}

func (b *batch) phone() (apix.Unit, error) {
	s := phonecallstore.New(b.docs, crypt.New(b.secret), newID)
	c := clock.System{}
	off := darkProviders{}
	return phonecalls.Unit(phonecalls.Ports{
		Numbers:      s,
		Claims:       s,
		Overrides:    s,
		Provider:     off,
		Signer:       off,
		Usage:        phonecallstore.NewUsage(b.redis),
		Entitlements: entitlementstore.NewPlans(b.docs, c, entitlementstore.PlanConfig{}),
		Clock:        c,
	}), nil
}

func (b *batch) promoter() (stagedtaskstore.Promoter, error) {
	if b.mode == 0 {
		return stagedtaskstore.Promoter{}, nil
	}
	s, err := stagedtaskstore.NewResolution(b.docs, b.redis, clock.System{})
	if err != nil {
		return stagedtaskstore.Promoter{}, err
	}
	return stagedtaskstore.Promoter{ResolutionStore: s, Items: b.itemStore().Invalidator(),
		EmptyTTL: stagedtaskstore.PromotionTTL(os.Getenv("OMI_STAGED_TASK_PROMOTE_EMPTY_CACHE_ENABLED"), os.Getenv("OMI_STAGED_PROMOTE_LONG_TTL_ENABLED")),
	}, nil
}

func (b *batch) createCandidate() (apix.Unit, error) {
	store, err := b.promoter()
	return stagedtasks.CreateUnit(store), err
}

func (b *batch) promote() (apix.Unit, error) {
	store, err := b.promoter()
	return stagedtasks.PromotionUnit(store), err
}

func (b *batch) staging() (apix.Unit, error) {
	store, err := b.promoter()
	return stagedtasks.WritesUnit(store), err
}

func (b *batch) voiceInbox() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.Inbox(nil), nil
	}
	store, err := voiceproxystore.NewVoicePrefs(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	return voiceproxy.Inbox(store), nil
}

func (b *batch) dreamCohort() (apix.Unit, error) {
	enabled := dreamcohort.Enabled(os.Getenv("DREAM_AGENT_ENABLED"), os.Getenv("CAPTURE_COVERAGE_MODE"))
	return dreamcohort.Unit(dreamcohortstore.New(b.docs, clock.System{}, enabled)), nil
}

func (b *batch) agentInbox() (apix.Unit, error) {
	return voiceproxy.AgentRoutes(voiceproxystore.AgentInbox{Docs: b.docs, Clock: clock.System{}, Codec: crypt.New(b.secret)}, inboxwire.Key, &inboxwire.Wake{Redis: b.voiceRedis, Drain: b.drain}), nil
}

func (b *batch) entityPages() (apix.Unit, error) {
	enabled := strings.EqualFold(strings.TrimSpace(os.Getenv("REVIEW_SURFACE_MODE")), "on")
	reader := reviewwire.Reader(b.docs, clock.System{}, b.secret, listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS")), listReadBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")))
	return review.Pages(reader.WithAudience(os.Getenv), enabled), nil
}

func (b *batch) messagingProofs() (apix.Unit, error) {
	return integrationstail.ProofUnit(integrationsstore.ProofMinter(b.docs, clock.System{}, os.LookupEnv, rand.Reader)), nil
}

func (b *batch) messagingSettings() (apix.Unit, error) {
	return integrationstail.SettingsUnit(integrationstailstore.Store{Docs: b.docs}), nil
}
