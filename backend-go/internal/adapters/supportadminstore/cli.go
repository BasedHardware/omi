package supportadminstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"path"
	"strconv"
	"time"

	"google.golang.org/api/identitytoolkit/v1"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	api "github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// EmailDirectory uses Identity Platform's project-scoped Firebase Admin lookup.
type EmailDirectory struct {
	project string
	client  *identitytoolkit.Service
}

// NewEmailDirectory accepts a loopback Auth emulator URL for local runs.
func NewEmailDirectory(ctx context.Context, project, emulatorURL string) (EmailDirectory, error) {
	var opts []option.ClientOption
	if emulatorURL != "" {
		opts = append(opts, option.WithEndpoint(emulatorURL+"/identitytoolkit.googleapis.com/"), option.WithoutAuthentication())
	}
	client, err := identitytoolkit.NewService(ctx, opts...)
	return EmailDirectory{project, client}, err
}

// ResolveEmail returns the single account matching the normalized address.
func (d EmailDirectory) ResolveEmail(ctx context.Context, call apix.Call, email string) (string, error) {
	if err := call.Err(); err != nil {
		return "", err
	}
	if d.client == nil {
		return "", errors.New("support directory unavailable")
	}
	result, err := d.client.Projects.Accounts_.Lookup(d.project, &identitytoolkit.GoogleCloudIdentitytoolkitV1GetAccountInfoRequest{Email: []string{email}}).Context(ctx).Do()
	if err != nil {
		return "", err
	}
	if len(result.Users) == 0 {
		return "", api.ErrNotFound
	}
	if len(result.Users) != 1 || result.Users[0] == nil || result.Users[0].LocalId == "" {
		return "", errors.New("invalid support lookup response")
	}
	return result.Users[0].LocalId, nil
}

// SupportPorts keeps role, customer and audit reads on the selected data plane.
func SupportPorts(docs *docstore.Store, d EmailDirectory, c clock.Clock) api.Ports {
	local := ownerDocuments{docs}
	s := &Store{pinned: docs, directory: local}
	return api.Ports{Clock: c, Directory: d, Accounts: s, Conversations: s, FairUse: s, SupportLog: s}
}

// Legacy persists the support CLI compatibility record after a successful read.
func (s *Store) Legacy(ctx context.Context, call apix.Call, a api.LegacyAudit) error {
	if err := call.Err(); err != nil {
		return err
	}
	principal := call.Principal()
	if principal.Class != apix.AuthFirebaseUser || principal.Tenant != a.ActorUID || a.ActorUID == "" || principal.RateKey != a.ActorUID {
		return docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("support_audit_log", rand.Text())
	if err != nil {
		return err
	}
	digest := sha256.Sum256([]byte(a.Email))
	row := map[string]any{"actor_uid": a.ActorUID, "action": a.Action, "target_uid": a.Target.String(), "email_sha256": hex.EncodeToString(digest[:]), "at": docstore.ServerTimestamp}
	if a.Action == "trace" {
		row["window_from"], row["window_to"] = a.From, a.To
	}
	return s.pinned.Global(ctx, func(tx *docstore.GlobalTx) error { return tx.Create(ref, row) })
}

// ReadAccount reads the stored plan, including inactive plans, and the UTC calendar month.
func (s *Store) ReadAccount(ctx context.Context, call apix.Call, uid api.TargetUID, now time.Time) (api.AccountUsage, error) {
	var account api.AccountUsage
	if err := call.Err(); err != nil {
		return account, err
	}
	live := ownerCall{uid, ctx.Err}
	var user map[string]any
	_, err := s.pinned.ReadTenantRoot(ctx, live, []string{"subscription", "stripe_renewal_state", "last_active_at", "last_active_platform"}, &user)
	if err != nil {
		return account, err
	}
	account, err = accountFields(user)
	if err != nil {
		return account, err
	}
	month := now.UTC()
	err = s.pinned.ReadTenant(ctx, live, func(tx docstore.TenantReadTx) error {
		account.TranscriptionUsed = 0
		q := docstore.Stream{Collection: "hourly_usage", Fields: []string{"transcription_seconds", "month"},
			Filters: []docstore.Filter{{Field: "year", Operator: "==", Value: month.Year()}, {Field: "month", Operator: "==", Value: int(month.Month())}}}
		return tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
			if v, ok := row.Fields["transcription_seconds"]; ok {
				switch n := v.(type) {
				case int64:
					account.TranscriptionUsed += float64(n)
				case float64:
					account.TranscriptionUsed += n
				default:
					return true, errors.New("invalid hourly usage")
				}
			}
			return false, nil
		})
	})
	return account, err
}

func accountFields(user map[string]any) (api.AccountUsage, error) {
	var a api.AccountUsage
	sub, err := rules.ParseSubscription(user, false)
	if err != nil {
		return a, err
	}
	a.Plan = sub.Plan
	if t := user["last_active_at"]; t != nil {
		stamp, ok := t.(time.Time)
		if !ok {
			text, isString := t.(string)
			if !isString {
				return a, rules.ErrSubscription
			}
			stamp, err = time.Parse(time.RFC3339Nano, text)
			if err != nil {
				return a, err
			}
		}
		a.LastActiveAt = &stamp
	}
	if value := user["last_active_platform"]; value != nil {
		platform, ok := value.(string)
		if !ok {
			return a, rules.ErrSubscription
		}
		a.LastActivePlatform = &platform
	}
	err = setTranscriptionLimit(user, &a)
	return a, err
}

func setTranscriptionLimit(user map[string]any, a *api.AccountUsage) error {
	var err error
	if stored, ok := user["subscription"].(map[string]any); ok {
		if limits, ok := stored["limits"].(map[string]any); ok && limits["transcription_seconds"] != nil {
			var limit int64
			switch n := limits["transcription_seconds"].(type) {
			case int64:
				limit = n
			case float64:
				limit = int64(n)
			case string:
				limit, err = strconv.ParseInt(n, 10, 64)
			default:
				return rules.ErrSubscription
			}
			a.TranscriptionLimit = &limit
			return err
		}
	}
	if limit, finite := map[string]int64{"basic": 18000, "plus": 90000}[a.Plan]; finite {
		a.TranscriptionLimit = &limit
	}
	return nil
}

// ReadWindow includes discarded and deleted lifecycle rows, in descending Firestore order.
func (s *Store) ReadWindow(ctx context.Context, call apix.Call, uid api.TargetUID, w api.Window, limit int) ([]api.ConversationMetadata, error) {
	scan := docstore.GroupScan{Collection: "conversations", Fields: []string{"started_at", "finished_at", "status", "postprocessing.status", "postprocessing_status", "audio_files", "transcript_segments_compressed", "discarded", "deleted"},
		Filters: []docstore.Filter{{Field: "started_at", Operator: ">=", Value: w.From}, {Field: "started_at", Operator: "<=", Value: w.To}},
		Orders:  []docstore.ScanOrder{{Field: "started_at", Descending: true}}, DocumentIDDescending: true, Limit: limit}
	rows, err := (ownerDocuments{s.pinned}).ScanChildren(ctx, call, uid, scan)
	if err != nil {
		return nil, err
	}
	result := make([]api.ConversationMetadata, len(rows))
	for i, row := range rows[:min(len(rows), limit-1)] {
		if _, found := row.Fields["status"]; !found && limit == 201 {
			continue
		}
		result[i], err = metadata(row)
		if err != nil {
			return nil, err
		}
	}
	return result, nil
}

func metadata(row docstore.ScanRow) (api.ConversationMetadata, error) {
	f := row.Fields
	m := api.ConversationMetadata{ID: path.Base(row.Path), Deleted: f["deleted"] == true, Discarded: f["discarded"] == true, HasTranscript: f["transcript_segments_compressed"] == true}
	if _, exists := f["status"]; !exists {
		return m, errors.New("missing conversation status")
	}
	status, ok := f["status"].(string)
	started, valid := f["started_at"].(time.Time)
	if !ok || !valid {
		return m, errors.New("invalid conversation metadata")
	}
	m.Status, m.StartedAt = status, started
	if t, hasEnd := f["finished_at"].(time.Time); hasEnd {
		m.FinishedAt = &t
	}
	audio, ok := f["audio_files"].([]any)
	m.AudioPresent = ok && len(audio) > 0
	post, present := f["postprocessing_status"]
	if !present {
		if nested, ok := f["postprocessing"].(map[string]any); ok {
			post = nested["status"]
		}
	}
	if post != nil {
		value, isText := post.(string)
		if !isText {
			return m, errors.New("invalid postprocessing status")
		}
		switch value {
		case "not_started", "in_progress", "completed", "canceled", "failed":
			m.PostprocessingStatus = &value
		default:
			return m, errors.New("invalid postprocessing status")
		}
	}
	return m, nil
}

// Resolve and Trace serve the service-account API with the same read projections.
func (p Inspections) Resolve(ctx context.Context, c apix.Call, email string) (string, error) {
	uid, err := p.Directory.ResolveEmail(ctx, c, email)
	if errors.Is(err, api.ErrNotFound) {
		return "", nil
	}
	return uid, err
}

// Inspections shares the Firebase CLI's bounded read ports.
type Inspections struct{ api.Ports }

// Trace keeps one extra row as the truncation signal.
func (p Inspections) Trace(ctx context.Context, c apix.Call, uid string, from, to time.Time, limit int) ([]map[string]any, error) {
	target, ok := api.ParseTarget(uid)
	if !ok {
		return nil, docstore.ErrOwnerMismatch
	}
	rows, err := p.Conversations.ReadWindow(ctx, c, target, api.Window{From: from, To: to}, limit)
	if err != nil {
		return nil, err
	}
	out := make([]map[string]any, len(rows))
	for i, row := range rows[:min(limit-1, len(rows))] {
		if row.ID == "" {
			continue
		}
		out[i] = api.TraceRow(row)
	}
	return out, nil
}

// Transcription reads the same usage window as the Firebase lookup.
func (p Inspections) Transcription(ctx context.Context, c apix.Call, uid string, now time.Time) (map[string]any, error) {
	target, ok := api.ParseTarget(uid)
	if !ok {
		return nil, docstore.ErrOwnerMismatch
	}
	a, err := p.Accounts.ReadAccount(ctx, c, target, now)
	if err != nil {
		return nil, err
	}
	state, err := p.FairUse.State(ctx, c, target)
	if err != nil {
		return nil, err
	}
	stage, present := state.Fields["stage"]
	if !present {
		stage = "none"
	}
	var remaining any
	if a.TranscriptionLimit != nil {
		remaining = max(0, float64(*a.TranscriptionLimit)-a.TranscriptionUsed)
	}
	return map[string]any{"plan": a.Plan, "used_seconds": a.TranscriptionUsed, "limit_seconds": a.TranscriptionLimit, "remaining_seconds": remaining, "fair_use_stage": stage}, nil
}
