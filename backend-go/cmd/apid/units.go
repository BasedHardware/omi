package main

import (
	"context"
	"crypto/rand"
	"log/slog"
	"os"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/reviewwire"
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
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pipelinehttpstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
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
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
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

func (b *batch) integrationWrites() (apix.Unit, error) {
	if b.docs == nil {
		return integrations.Writes(nil, nil), nil
	}
	store, err := integrationsstore.New(b.docs, b.redis)
	if err != nil {
		return apix.Unit{}, err
	}
	return integrations.Writes(store, clock.System{}), nil
}

func (b *batch) integrations() (apix.Unit, error) {
	if b.docs == nil {
		return integrations.UserUnit(integrations.Handlers{}), nil
	}
	store, err := integrationsstore.New(b.docs, b.redis)
	if err != nil {
		return apix.Unit{}, err
	}
	return integrations.UserUnit(integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}, integrationsstore.Views{})), nil
}

func (b *batch) memories() (apix.Unit, error) { return memories.Unit(memorystore.New(b.docs)), nil }

func reviewSettings() (bool, bool) {
	enabled := strings.EqualFold(strings.TrimSpace(os.Getenv("REVIEW_SURFACE_MODE")), "on")
	spaces := strings.EqualFold(os.Getenv("SPACES_SYNC_API_ENABLED"), "true")
	return enabled, spaces
}

func (b *batch) review() (apix.Unit, error) {
	enabled, spaces := reviewSettings()
	c := clock.System{}
	u := review.Unit(reviewstore.New(b.docs, c, b.secret, nil), enabled, func() bool { return review.OpenLoopsEnabled(os.Getenv("OPEN_LOOPS_ENABLED")) })
	journal := reviewwire.Changes(b.docs, c, b.secret)
	if b.metrics != nil {
		if err := journal.CountHidden(b.metrics); err != nil {
			return apix.Unit{}, err
		}
	}
	changes := review.ChangesUnit(journal, reviewstore.NewSpaces(nil, nil, c), enabled, spaces)
	u.Routes = append(u.Routes, changes.Routes...)
	u.Reasons = review.Reasons()
	return u, nil
}

// chats signs chat file thumbnails from Python's signed URL cache, and signs the rest itself
// only when CHAT_THUMBNAIL_SIGNER_EMAIL names a signer. A thumbnail neither can answer refuses the page (503), counted
// from startup.
func (b *batch) chats() (apix.Unit, error) {
	codec := crypt.New(b.secret)
	signing, err := chatSigningConfig(os.Getenv)
	if err != nil {
		return apix.Unit{}, err
	}
	thumbs := &chatsessionstore.Thumbnails{Bucket: signing.Bucket, RefuseFailed: true}
	if signing.SignerEmail != "" {
		if thumbs.Sign, err = b.chatSigner(signing); err != nil {
			return apix.Unit{}, err
		}
	}
	if b.redis != nil {
		thumbs.Cache = chatsessionstore.RedisURLCache{Redis: b.redis}
	}
	if b.metrics != nil {
		refused := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_chat_thumbnail_unsigned_total",
			Help: "Chat history pages apid refused (503) holding a thumbnail neither Python's signed URL cache nor apid's own signer could answer."})
		if err := b.metrics.Register(refused); err != nil {
			return apix.Unit{}, err
		}
		thumbs.Refused = refused.Inc
	}
	s := chatsessionstore.New(b.docs, clock.System{}, uuid.NewString, &codec).WithThumbnails(thumbs)
	// Staged activation: channel-session merge stays default-safe (off) until a separate
	// deploy-approved Helm PR binds OMI_MESSAGING_CHANNEL_POLICY / OMI_MESSAGING_CHANNELS on apid.
	s.SessionCohort = integrationsstore.SessionCohort(os.LookupEnv)
	// The managed gateway has no file-delete operation. Leave DeleteProviderFile
	// unset so account wipe retains the provider IDs after text is scrubbed.
	return chatsessions.Unit(s, s), nil
}

func (b *batch) initConversationReads() error {
	if b.metrics != nil && b.conversationReads == nil {
		m, err := conversationviews.NewReadMetrics(b.metrics)
		if err != nil {
			return err
		}
		b.conversationReads = m
	}
	return nil
}

func (b *batch) conversations() (apix.Unit, error) {
	if err := b.initConversationReads(); err != nil {
		return apix.Unit{}, err
	}
	list := b.listConfig()
	list.Redis = homemode.RedisExists(b.redis)
	views := conversationviews.New(b.docs, crypt.New(b.secret)).WithBatchStage(strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE"))), slog.Default()).WithList(list, clock.System{}, b.conversationReads)
	views.ObserveDamage = b.observeDamage
	return conversations.Unit(views, clock.System{}), nil
}

func (b *batch) listConfig() conversationviews.ListConfig {
	list := b.conversationList
	if list.Home == nil {
		list.Home = cardHomeConfig()
	}
	if b.flags != nil {
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		list.ExperimentEnabled = gate.Enabled
		list.FreeHistory = func(ctx context.Context, call apix.Call) (string, bool) {
			return gate.FreshPayload(ctx, call, historygate.Key, historygate.MaxFlagAge)
		}
	}
	return list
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
	s := folderstore.New(b.docs, newID)
	views := conversationviews.New(b.docs, crypt.New(b.secret)).WithList(b.listConfig(), clock.System{}, nil)
	views.ObserveDamage = b.observeDamage
	return folders.Unit(folders.Ports{Folders: s, Membership: s, Views: views, Clock: clock.System{}}), nil
}

func (b *batch) itemStore() *actionitemstore.Store {
	return actionitemstore.New(b.docs, b.redis, b.jobs, clock.System{}, actionitemstore.Config{})
}

func (b *batch) goals() (apix.Unit, error) {
	return goals.Unit(goalstore.New(b.docs, clock.System{}, rand.Text, b.itemStore().Invalidator()))
}

func (b *batch) insights() (apix.Unit, error) {
	return insights.Unit(insightstore.New(b.docs, clock.System{}, rand.Text, b.cursorKey, b.cursorTTL)), nil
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
		RemindersDisabled: stagedtaskstore.ReminderPolicyDisabled(os.LookupEnv("ACTION_ITEM_REMINDER_REDESIGN_ENABLED")),
		EmptyTTL:          stagedtaskstore.PromotionTTL(os.Getenv("OMI_STAGED_TASK_PROMOTE_EMPTY_CACHE_ENABLED"), os.Getenv("OMI_STAGED_PROMOTE_LONG_TTL_ENABLED")),
	}, nil
}

func (b *batch) createCandidate() (apix.Unit, error) {
	store, err := b.promoter()
	return stagedtasks.CreateUnit(store), err
}

func (b *batch) staging() (apix.Unit, error) {
	store, err := b.promoter()
	return stagedtasks.WritesUnit(store), err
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
	store.ObserveDamage = b.observeDamage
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
	s := usercontentstore.New(b.docs, b.redis, c, rand.Text)
	people := usercontentstore.New(b.docs, b.redis, c, nil)
	b.bindPeople(people)
	u := usercontent.Unit(usercontent.Ports{Ratings: s, Usage: s, Recaps: people, Profiles: s, People: people}, c)
	extra := usercontentstore.NewSliceB(s, usercontentstore.SliceBConfig{ShareIndex: usercontentstore.RedisRecapShareIndex{Cache: b.redis}})
	v := usercontent.SliceBUnit(extra, extra)
	u.Routes = append(u.Routes, v.Routes...)
	for _, reason := range v.Reasons {
		if !slices.Contains(u.Reasons, reason) {
			u.Reasons = append(u.Reasons, reason)
		}
	}
	return u, nil
}

func (b *batch) frames() (apix.Unit, error) {
	s := screenframestore.Store{Docs: b.docs, Clock: clock.System{}, Codec: crypt.New(b.secret)}
	return screenframes.Unit(screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, NewID: rand.Text}), nil
}

func (b *batch) workIntents() (apix.Unit, error) {
	if err := b.requireTaskIndexOff(); err != nil {
		return apix.Unit{}, err
	}
	return workstreams.IntentUnit(workstreamstore.Intents{Store: workstreamstore.New(b.docs, clock.System{}, nil), Items: b.itemStore().Invalidator()}), nil
}

func (b *batch) workstreamDetail() (apix.Unit, error) {
	return workstreams.DetailUnit(workstreamstore.New(b.docs, clock.System{}, nil).Detail(goalstore.WorkstreamTasks)), nil
}

func (b *batch) workstreams() (apix.Unit, error) {
	c := clock.System{}
	s := workstreamstore.New(b.docs, c, newID)
	return workstreams.Unit(workstreams.Ports{
		Focus:       s,
		Attention:   s,
		Events:      s,
		Checkpoints: s,
		Artifacts:   s,
		Workstreams: s,
		Association: darkProviders{},
	}, c), nil
}

func (b *batch) actionItems() (apix.Unit, error) {
	c := clock.System{}
	s := actionitemstore.New(b.docs, b.redis, b.jobs, c, actionitemstore.Config{SourceLinks: true})
	return actionitems.Unit(actionitems.Ports{
		Reader:        s,
		Conversations: s,
		Writer:        s,
		Cache:         s,
		Shares:        s,
		Search:        taskSearch{s},
		Directory:     taskDirectory{b},
		Throttle:      b,
		Links:         s,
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

func (b *batch) dreamCohort() (apix.Unit, error) {
	enabled := dreamcohort.Enabled(os.Getenv("DREAM_AGENT_ENABLED"))
	return dreamcohort.Unit(dreamcohortstore.New(b.docs, clock.System{}, enabled)), nil
}

func supportUserAuth(firebase apix.Authenticator) apix.Authenticator {
	return dreamcohort.Firebase{Authenticator: firebase}
}
