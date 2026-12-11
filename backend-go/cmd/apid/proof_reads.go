package main

import (
	"context"
	"math/big"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	actionitemsrules "github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	appscatalogrules "github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	desktoprules "github.com/BasedHardware/omi/backend-go/internal/api/desktop/rules"
	edgerules "github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	phonecallsrules "github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	telemetryrules "github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	updatesrules "github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The offline proof reads an immutable empty account with control generation 7.
// Mixed ports embed an unbound interface for excluded methods only. Invoking
// one is a proof failure. No adapter, connection, queue or cache is opened.

type actionitemsReads struct{ actionitems.Shares }

func (actionitemsReads) Get(context.Context, apix.Call, string) (actionitemsrules.Fields, bool, error) {
	return actionitemsrules.Fields{}, false, nil
}
func (actionitemsReads) GetMany(context.Context, apix.Call, []string) ([]actionitemsrules.Fields, error) {
	return []actionitemsrules.Fields{}, nil
}
func (actionitemsReads) List(context.Context, apix.Call, actionitems.ListQuery) (actionitems.ListResult, error) {
	return actionitems.ListResult{}, nil
}
func (actionitemsReads) IDs(context.Context, apix.Call, *bool, actionitems.Budget) ([]string, bool, error) {
	return []string{}, false, nil
}
func (actionitemsReads) PendingSync(context.Context, apix.Call) ([]actionitemsrules.Row, []actionitemsrules.Row, error) {
	return []actionitemsrules.Row{}, []actionitemsrules.Row{}, nil
}
func (actionitemsReads) Count(context.Context, apix.Call, string) (actionitemsrules.Counts, error) {
	return actionitemsrules.Counts{}, nil
}
func (actionitemsReads) Conversation(context.Context, apix.Call, string) (actionitems.ConversationState, error) {
	return actionitems.ConversationState{}, nil
}
func (actionitemsReads) GetShare(context.Context, apix.Call, string) (actionitems.Share, bool) {
	return actionitems.Share{}, false
}
func (actionitemsReads) ReadGranted(context.Context, apix.Call, actionitems.Share) ([]actionitemsrules.Fields, error) {
	return []actionitemsrules.Fields{}, nil
}
func (actionitemsReads) Search(context.Context, apix.Call, string, int) ([]string, error) {
	return []string{}, nil
}

type appscatalogReads struct {
	appscatalog.Viewer
	appscatalog.Signals
}

func (appscatalogReads) Enabled(context.Context, apix.Call) ([]string, error) { return []string{}, nil }
func (appscatalogReads) Tester(context.Context, apix.Call) (appscatalog.TesterGrant, error) {
	return appscatalog.TesterGrant{}, nil
}
func (appscatalogReads) Reviews(context.Context, apix.Call, []string) (map[string][]appscatalogrules.ReviewEntry, error) {
	return map[string][]appscatalogrules.ReviewEntry{}, nil
}

type chatsessionsReads struct {
	chatsessions.SessionStore
	chatsessions.MessageStore
}

func (chatsessionsReads) List(context.Context, apix.Call, chatsessions.SessionList) ([]chatsessions.Session, error) {
	return []chatsessions.Session{}, nil
}
func (chatsessionsReads) Get(context.Context, apix.Call, string) (chatsessions.Session, error) {
	return chatsessions.Session{}, nil
}
func (chatsessionsReads) Messages(context.Context, apix.Call, chatsessions.MessageQuery) ([]chatsessions.Message, error) {
	return []chatsessions.Message{}, nil
}
func (chatsessionsReads) Reconcile(context.Context, apix.Call, chatsessions.MessageQuery) (chatsessions.ReconcilePage, error) {
	return chatsessions.ReconcilePage{}, nil
}
func (chatsessionsReads) Count(context.Context, apix.Call, struct{}) (chatsessions.Count, error) {
	return chatsessions.Count{}, nil
}

type conversationsReads struct{}

func (conversationsReads) Detail(context.Context, apix.Call, conversations.DetailQuery) (conversations.Detail, error) {
	return conversations.Detail{}, nil
}
func (conversationsReads) List(context.Context, apix.Call, conversations.Filter) (conversations.Page, error) {
	return conversations.Page{}, nil
}
func (conversationsReads) Count(context.Context, apix.Call, conversations.Filter) (int, error) {
	return 0, nil
}
func (conversationsReads) NoiseCounts(context.Context, apix.Call, conversations.NoiseQuery) (conversations.NoiseCounts, error) {
	return conversations.NoiseCounts{}, nil
}
func (conversationsReads) Photos(context.Context, apix.Call, string) ([]conversations.Photo, error) {
	return []conversations.Photo{}, nil
}
func (conversationsReads) Transcripts(context.Context, apix.Call, string) (map[string][]conversations.Segment, error) {
	return map[string][]conversations.Segment{}, nil
}
func (conversationsReads) Recording(context.Context, apix.Call, string) (bool, error) {
	return false, nil
}
func (conversationsReads) Shared(context.Context, apix.Call, string) (conversations.Detail, error) {
	return conversations.Detail{}, nil
}

type edgeReads struct{}

func (edgeReads) Snapshot(context.Context, apix.Call) edgerules.FlagSnapshot {
	return edgerules.FlagSnapshot{}
}
func (edgeReads) Categories(context.Context, apix.Call) ([]edgerules.TrendCategory, error) {
	return []edgerules.TrendCategory{}, nil
}
func (edgeReads) Topics(context.Context, apix.Call, string) ([]edgerules.TrendTopic, error) {
	return []edgerules.TrendTopic{}, nil
}
func (edgeReads) Expose(context.Context, apix.Call) (string, []byte, error) { return "", []byte{}, nil }

type entitlementsReads struct{}

func (entitlementsReads) Summary(context.Context, apix.Call, string) (entitlements.Summary, error) {
	return entitlements.Summary{}, nil
}
func (entitlementsReads) Total(context.Context, apix.Call) (float64, error) { return 0, nil }
func (entitlementsReads) Usage(context.Context, apix.Call, string, string, time.Time) (entitlements.Usage, error) {
	return entitlements.Usage{}, nil
}

type foldersReads struct{ folders.Folders }

func (foldersReads) Get(context.Context, apix.Call, string) (folders.Folder, error) {
	return folders.Folder{}, nil
}
func (foldersReads) One(context.Context, apix.Call, string) (folders.View, error) {
	return folders.View{}, nil
}
func (foldersReads) InFolder(context.Context, apix.Call, string, folders.Page) ([]folders.View, error) {
	return []folders.View{}, nil
}

type goalsReads struct{ goals.Store }

func (goalsReads) Read(context.Context, apix.Call, goals.Read) (any, error) {
	return goals.Document{}, nil
}

type insightsReads struct{ insights.Store }

func (insightsReads) ListAdvice(context.Context, apix.Call, insights.AdviceQuery) ([]insights.Advice, error) {
	return []insights.Advice{}, nil
}
func (insightsReads) Wrapped(context.Context, apix.Call, int) (insights.Wrapped, error) {
	return insights.Wrapped{}, nil
}
func (insightsReads) Graph(context.Context, apix.Call, struct{}) (insights.Graph, error) {
	return insights.Graph{}, nil
}
func (insightsReads) CanonicalGraph(context.Context, apix.Call, insights.GraphQuery) (insights.GraphPage, error) {
	return insights.GraphPage{}, nil
}

type memoriesReads struct{}

func (memoriesReads) ReviewDetail(context.Context, apix.Call, string) (map[string]any, error) {
	return map[string]any{}, nil
}

type phonecallsReads struct {
	phonecalls.Numbers
	phonecalls.Usage
}

func (phonecallsReads) List(context.Context, apix.Call) ([]phonecalls.Number, error) {
	return []phonecalls.Number{}, nil
}
func (phonecallsReads) Count(context.Context, apix.Call, time.Time) (int64, error) { return 0, nil }
func (phonecallsReads) Plan(context.Context, apix.Call) (phonecallsrules.Plan, error) {
	return phonecallsrules.Plan{}, nil
}
func (phonecallsReads) Config(context.Context, apix.Call) (map[string]any, error) {
	return map[string]any{}, nil
}

type reviewReads struct{}

func (reviewReads) Projects(context.Context, apix.Call) ([]review.Entity, error) {
	return []review.Entity{}, nil
}
func (reviewReads) OpenLoops(context.Context, apix.Call, *time.Location) ([]review.Card, error) {
	return []review.Card{}, nil
}
func (reviewReads) Changes(context.Context, apix.Call, string) (review.ChangesPage, error) {
	return review.ChangesPage{}, nil
}
func (reviewReads) SpaceRoute(context.Context, apix.Call) (string, bool, error) {
	return "", false, nil
}
func (reviewReads) SpaceChanges(context.Context, apix.Call, *big.Int, int) (review.SpaceChangesPage, error) {
	return review.SpaceChangesPage{}, nil
}

type screenframesReads struct {
	screenframes.ActivityStore
	screenframes.RequestStore
	screenframes.PromotionStore
	screenframes.ScreenshotStore
	screenframes.Objects
}

func (screenframesReads) ListActivity(context.Context, apix.Call, screenframes.ActivityQuery) ([]screenframes.ActivityRow, error) {
	return []screenframes.ActivityRow{}, nil
}
func (screenframesReads) Status(context.Context, apix.Call, string, int64) (screenframes.FrameRequest, error) {
	return screenframes.FrameRequest{}, nil
}
func (screenframesReads) Photo(context.Context, apix.Call, string, string) (string, string, error) {
	return "", "", nil
}
func (screenframesReads) Generation(context.Context, apix.Call, int64) error { return nil }
func (screenframesReads) Settings(_ context.Context, _ apix.Call, patch *bool) (bool, error) {
	if patch != nil {
		panic("unexpected write")
	}
	return false, nil
}
func (screenframesReads) FrameSet(context.Context, apix.Call, string, string, bool) (screenframes.StoredSet, error) {
	return screenframes.StoredSet{}, nil
}
func (screenframesReads) SharedSet(context.Context, apix.Call, string, string) (screenframes.StoredSet, error) {
	return screenframes.StoredSet{}, nil
}
func (screenframesReads) Read(context.Context, apix.Call, screenframes.Object) ([]byte, error) {
	return []byte{}, nil
}
func (screenframesReads) Sign(context.Context, apix.Call, screenframes.Object) (screenframes.SignedPair, error) {
	return screenframes.SignedPair{}, nil
}

type stagedtasksReads struct{}

func (stagedtasksReads) Control(context.Context, apix.Call) (int64, error) { return 7, nil }
func (stagedtasksReads) Candidate(context.Context, apix.Call, string) (stagedtasks.Document, error) {
	return stagedtasks.Document{}, nil
}
func (stagedtasksReads) Candidates(context.Context, apix.Call, string, int, int) (stagedtasks.Page, error) {
	return stagedtasks.Page{}, nil
}
func (stagedtasksReads) Suggested(context.Context, apix.Call, time.Time) ([]stagedtasks.Document, map[string]bool, error) {
	return []stagedtasks.Document{}, map[string]bool{}, nil
}
func (stagedtasksReads) Projection(context.Context, apix.Call) ([]stagedtasks.Document, []stagedtasks.Document, error) {
	return []stagedtasks.Document{}, []stagedtasks.Document{}, nil
}
func (stagedtasksReads) Inventory(context.Context, apix.Call, string, int) (int64, []string, error) {
	return 0, []string{}, nil
}

type telemetryReads struct {
	telemetry.Announcements
	telemetry.AnnouncementAdmin
	telemetry.Metrics
}

func (telemetryReads) Days(context.Context, apix.Call, []string) (map[string]telemetryrules.QueryDay, error) {
	return map[string]telemetryrules.QueryDay{}, nil
}
func (telemetryReads) Roster(context.Context, apix.Call, []string) (telemetryrules.Roster, error) {
	return telemetryrules.Roster{}, nil
}
func (telemetryReads) Changelogs(context.Context, apix.Call) ([]telemetryrules.Announcement, error) {
	return []telemetryrules.Announcement{}, nil
}
func (telemetryReads) Features(context.Context, apix.Call, string, string) ([]telemetryrules.Announcement, error) {
	return []telemetryrules.Announcement{}, nil
}
func (telemetryReads) General(context.Context, apix.Call) ([]telemetryrules.Announcement, error) {
	return []telemetryrules.Announcement{}, nil
}
func (telemetryReads) List(context.Context, apix.Call, string, bool) ([]telemetryrules.Announcement, error) {
	return []telemetryrules.Announcement{}, nil
}
func (telemetryReads) Get(context.Context, apix.Call, string) (telemetryrules.Announcement, bool, error) {
	return telemetryrules.Announcement{}, false, nil
}
func (telemetryReads) Ingest(telemetry.IngestResult) {}
func (telemetryReads) ServedEmpty()                  {}

type updatesReads struct{}

func (updatesReads) Release(context.Context, apix.Call, string) (updatesrules.Manifest, bool, error) {
	return updatesrules.Manifest{}, false, nil
}
func (updatesReads) Current(context.Context, apix.Call, string) (updatesrules.PreviewManifest, bool, error) {
	return updatesrules.PreviewManifest{}, false, nil
}
func (updatesReads) Immutable(context.Context, apix.Call, string, string) (updatesrules.PreviewManifest, bool, error) {
	return updatesrules.PreviewManifest{}, false, nil
}
func (updatesReads) Document(context.Context, apix.Call) (map[string]any, bool, error) {
	return map[string]any{}, false, nil
}

type recapPort = usercontent.Recaps
type peoplePort = usercontent.People
type usercontentReads struct {
	usercontent.Ratings
	recapPort
	peoplePort
	usercontent.DeveloperWebhooks
}

func (usercontentReads) SummaryRating(context.Context, apix.Call, string) (*int64, error) {
	return new(int64), nil
}
func (usercontentReads) Recaps(context.Context, apix.Call, usercontent.Page) ([]usercontent.Record, error) {
	return []usercontent.Record{}, nil
}
func (usercontentReads) Recap(context.Context, apix.Call, string) (usercontent.Record, error) {
	return usercontent.Record{}, nil
}
func (usercontentReads) Shared(context.Context, apix.Call, string) (usercontent.Record, error) {
	return usercontent.Record{}, nil
}
func (usercontentReads) People(context.Context, apix.Call, usercontent.PersonOptions) ([]usercontent.Record, error) {
	return []usercontent.Record{}, nil
}
func (usercontentReads) Person(context.Context, apix.Call, string, usercontent.PersonOptions) (usercontent.Record, error) {
	return usercontent.Record{}, nil
}
func (usercontentReads) WebhookURL(context.Context, apix.Call, usercontent.WebhookType) (string, error) {
	return "", nil
}
func (usercontentReads) WebhookStatus(context.Context, apix.Call) (map[usercontent.WebhookType]bool, error) {
	return make(map[usercontent.WebhookType]bool), nil
}

type usersReads struct{ users.Store }

func (usersReads) Read(context.Context, apix.Call) (users.Settings, error) {
	return users.Settings{}, nil
}
func (usersReads) ReadProfile(context.Context, apix.Call) (*users.Profile, error) {
	return &users.Profile{}, nil
}
func (usersReads) Assistant(_ context.Context, _ apix.Call, patch map[string]any) (map[string]any, error) {
	if patch != nil {
		panic("unexpected write")
	}
	return map[string]any{}, nil
}

type workstreamsReads struct {
	workstreams.FocusStore
	workstreams.EventStore
	workstreams.CheckpointStore
	workstreams.ArtifactStore
}

func (workstreamsReads) ListFocus(context.Context, apix.Call, workstreams.FocusPage) ([]workstreams.FocusSession, error) {
	return []workstreams.FocusSession{}, nil
}
func (workstreamsReads) ListEvents(context.Context, apix.Call, workstreams.EventPage) ([]workstreams.Event, error) {
	return []workstreams.Event{}, nil
}
func (workstreamsReads) ListCheckpoints(context.Context, apix.Call, string) ([]workstreams.Checkpoint, error) {
	return []workstreams.Checkpoint{}, nil
}
func (workstreamsReads) ListArtifacts(context.Context, apix.Call, workstreams.ArtifactPage) ([]workstreams.Artifact, error) {
	return []workstreams.Artifact{}, nil
}

type noNotices struct{}

func (noNotices) Current(context.Context, apix.Call) *updatesrules.Notice { return nil }

type desktopReads struct{}

func (desktopReads) Ping(context.Context, apix.Call) desktoprules.ProbeResult {
	return desktoprules.ProbeReady
}
