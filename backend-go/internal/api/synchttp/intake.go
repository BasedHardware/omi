package synchttp

import (
	"context"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// UploadName selects the ordinary WAL intake and its compatibility routes.
const UploadName = "synchttp-upload"

const probeMethod = "PUT"

// ErrWALConflict preserves the unhandled Python receipt error on PUT.
var ErrWALConflict = errors.New("sync: inconsistent WAL handoff")

// UploadIntake owns custody from the original bytes through the committed
// session manifest. The slices are borrowed only for the duration of Submit.
type UploadIntake interface {
	recordSource
	retrySource
	PacketEnforced(uid string) bool
	Preflight(context.Context, apix.Call, Batch) (Admission, error)
	// Submit returns *RefusedError for a policy refusal it read under its barriers.
	Submit(context.Context, apix.Call, Batch, [][]byte) (Status, error)
	LookupUpload(context.Context, apix.Call, string) (Status, error)
}

// UploadUnit shares validation with the full sync surface. The session log
// itself owns the receipt, so this path never claims a sync_http_jobs row.
func UploadUnit(p Ports, intake UploadIntake, byokHeaders []string) (apix.Unit, error) {
	if len(byokHeaders) == 0 || intake == nil || p.Cache == nil || p.Store == nil || p.Clock == nil || len(p.Secret) == 0 {
		return apix.Unit{}, errors.New("incomplete sync upload configuration")
	}
	u := UploadDeclaration(byokHeaders)
	// One live decode/encryption working set per pod, including generation verification.
	processing := make(chan struct{}, 1)
	for i, route := range u.Routes {
		if route.Policy.StreamUpload {
			u.Routes[i].Refused = p.settle
		}
		u.Routes[i].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
			func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
				for _, key := range byokHeaders {
					if len(in.HeaderValues(key)) > 0 {
						return p.settleProbe(in, workerError(ErrUnavailable)), nil
					}
				}
				switch {
				case route.Method == probeMethod:
					o, err := p.uploadProbe(ctx, c, in, intake)
					return p.settleProbe(in, o), err
				case route.Pattern == local:
					return p.processUpload(ctx, c, in, intake, processing)
				default:
					return p.serve(ctx, c, in, route.Method, route.Pattern), nil
				}
			}, func(o output) output { return o })
	}
	return u, nil
}

// UploadDeclaration is inert. Mounting requires explicit write selection.
func UploadDeclaration(byokHeaders []string) apix.Unit {
	const retired = "/v1/sync-local-files"
	v1 := routePolicy("POST", retired)
	v1.AuthActivity = apix.AuthWithActivityHooks
	probe := routePolicy(probeMethod, local)
	probe.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	upload := routePolicy("POST", local)
	upload.StreamUpload = true
	upload.AuthActivity = apix.AuthWithActivityHooks
	probe.AuthActivity = apix.AuthWithActivityHooks
	upload.MaxBodyBytes = 1000*maxPart + (1 << 20)
	upload.Headers = append(upload.Headers, "X-Omi-Phone-First")
	upload.Headers = append(upload.Headers, byokHeaders...)
	probe.Headers = append(probe.Headers, byokHeaders...)
	return apix.Unit{Name: UploadName, Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{
		{Method: "POST", Pattern: retired, Policy: v1},
		{Method: "POST", Pattern: local, Policy: upload},
		{Method: probeMethod, Pattern: local, Policy: probe},
	}}
}

// A 204 asks for the multipart upload. Only an exact committed receipt
// can answer 202. A retry hint never enrolls or parks an owner.
func (p Ports) uploadProbe(ctx context.Context, c apix.Call, in apix.Input, intake UploadIntake) (output, error) {
	q, o := parseProbe(in)
	if o.Status != 0 {
		return o, nil
	}
	if in.Header("X-Omi-Wal-Receipt") != "lookup" {
		if q.Recovery != "prepare" {
			q.Recovery = ""
		}
		// Even an empty coverage header takes precedence over a retry handle.
		if len(in.HeaderValues("X-Omi-Wal-Coverage")) != 0 {
			q.Handle = ""
		}
		p.PacketDiff = intake.PacketEnforced(c.Tenant())
		return p.retryProbe(ctx, c, q, intake)
	}
	if o := p.throttle(ctx, c, "Receipt lookup throttled", true); o.Status != 0 {
		return o, nil
	}
	for _, f := range q.Files {
		if strings.Contains(f.Name, "/") || f.Name == "." {
			return detail(422, "Invalid receipt lookup"), nil
		}
	}
	status, err := intake.LookupUpload(ctx, c, p.identity(c.Tenant(), q.Files))
	if errors.Is(err, ErrWALConflict) || errors.Is(err, ErrInvalidStatus) {
		return internalFailure()
	}
	if err != nil {
		return workerError(err), nil
	}
	if !strings.HasPrefix(status.JobID, "bp_") || status.Reason == "batch_artifact_missing" ||
		(status.State != "queued" && status.State != "processing" && status.State != "completed") {
		return reply(204, nil), nil
	}
	return start(status, true), nil
}

// OrdinaryWAL excludes shapes whose custody needs a different authority.
func (b Batch) OrdinaryWAL() bool {
	journal := b.Headers["X-Omi-Upload-Journal-Recovery"]
	recovered := b.Headers["X-Omi-Upload-Recovered"]
	return (len(journal) == 0 || len(journal) == 1 && journal[0] == "fresh") &&
		(len(recovered) == 0 || len(recovered) == 1 && recovered[0] == "0") &&
		len(b.Files) > 0 && b.Session == "" && b.EndID == "" && b.Repair == "" &&
		len(b.Headers["X-Omi-Wal-Coverage-Recovery"]) == 0
}

func (p Ports) submitUpload(ctx context.Context, c apix.Call, b Batch, files []clip, intake UploadIntake, repair, trusted bool) output {
	ordinary := b.OrdinaryWAL()
	shape := b
	shape.Session = ""
	if repair || !shape.OrdinaryWAL() {
		return workerError(ErrUnavailable)
	}
	if !withinBounds(files) {
		return workerError(ErrUnavailable)
	}
	raw := make([][]byte, len(files))
	for i, f := range files {
		// The recovery clock requires separate source isolation. Never
		// silently reinterpret it as an ordinary session timestamp.
		if strings.Contains(f.Name, "_clke") || f.Timestamp < 1704067200 {
			return workerError(ErrUnavailable)
		}
		raw[i] = f.data
	}
	if b.Conversation != "" || b.Session != "" {
		answer, err := intake.Record(ctx, c, b, raw)
		if err != nil {
			return workerError(err)
		}
		if answer.Wait != "" || answer.Covered || answer.Status.JobID != "" {
			return p.recordReply(ctx, c, b, answer, files, trusted)
		}
	}
	if !ordinary {
		return workerError(ErrUnavailable)
	}
	a, err := intake.Preflight(ctx, c, b)
	if err != nil {
		return workerError(err)
	}
	if o := policyResult(a, &b); o.Status != 0 {
		return o
	}
	return submitted(ctx, c, b, raw, intake)
}

func submitted(ctx context.Context, c apix.Call, b Batch, raw [][]byte, intake UploadIntake) output {
	s, err := intake.Submit(ctx, c, b, raw)
	if errors.Is(err, ErrIncumbent) {
		return output{ForwardUpload: true}
	}
	if refused := (*RefusedError)(nil); errors.As(err, &refused) {
		if o := policyResult(refused.Admission, &b); o.Status != 0 {
			return o
		}
		return workerError(ErrUnavailable)
	}
	if err != nil {
		return workerError(err)
	}
	if c.Err() != nil || !SessionHandle(s.JobID) || s.Segments < 1 || s.Files != len(raw) || s.Poll == nil || s.State == "" {
		return workerError(ErrUnavailable)
	}
	return start(s, false)
}

// Keep the original multipart available until Submit starts custody. Only
// the established session owner may accept a batch on this path.
func (p Ports) ordinaryUpload(ctx context.Context, c apix.Call, in apix.Input, intake UploadIntake) output {
	forward := output{ForwardUpload: true}
	files, o := parts(in, false)
	if o.Status != 0 || ctx.Err() != nil {
		return forward
	}
	platform := strings.ToLower(strings.TrimSpace(in.Header("X-App-Platform")))
	if utf8.RuneCountInString(platform) > 64 {
		platform = ""
	}
	if len(platform) > 64 {
		return forward
	}
	b := Batch{ClientPlatform: platform, Received: p.Clock.Now(), Device: device(in), Conversation: query(in, "conversation_id")}
	const location = "X-Omi-Conversation-Geolocation"
	b.Headers = map[string][]string{location: in.HeaderValues(location)}
	if o = offsets(in, &b); o.Status != 0 {
		return forward
	}
	files = canonical(files)
	if len(files) == 0 {
		return reply(200, fields{"new_memories": []string{}, "updated_memories": []string{}})
	}
	if b.Conversation != "" {
		var target fields
		found, err := p.Store.Load(ctx, c, "conversations", b.Conversation, &target)
		if err != nil || !found || target["record_lane_owner"] != nil || target["deleted"] == true {
			return forward
		}
		memo, err := intake.RecordMemo(ctx, c, b.Conversation)
		if err != nil || memo.Wait != "" {
			return forward
		}
	}
	if o = validate(files, &b, float64(b.Received.UnixMicro())/1e6, false); o.Status != 0 {
		return forward
	}
	claims := make([]Claim, len(files))
	raw := make([][]byte, len(files))
	for i, f := range files {
		if strings.Contains(f.Name, "_clke") || f.Timestamp < 1704067200 {
			return forward
		}
		claims[i] = Claim{Name: f.Name, SHA256: f.SHA256}
		raw[i] = f.data
		b.Files = append(b.Files, f.File)
	}
	b.ContentID = p.identity(c.Tenant(), claims)
	admission, err := intake.Preflight(ctx, c, b)
	if err != nil || admission.Refuses(b) || ctx.Err() != nil {
		return forward
	}
	return submitted(ctx, c, b, raw, intake)
}

func (p Ports) processUpload(ctx context.Context, c apix.Call, in apix.Input, intake UploadIntake, processing chan struct{}) (output, error) {
	if p.OrdinaryOnly {
		// Leave the request budget for Python if another upload owns the decode slot.
		select {
		case processing <- struct{}{}:
			defer func() { <-processing }()
			return p.ordinaryUpload(ctx, c, in, intake), nil
		default:
			return output{ForwardUpload: true}, nil
		}
	}
	select {
	case processing <- struct{}{}:
		defer func() { <-processing }()
		return p.receive(ctx, c, in, false, intake), nil
	case <-ctx.Done():
		return output{}, ctx.Err()
	}
}
