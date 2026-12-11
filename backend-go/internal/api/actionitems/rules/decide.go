package rules

import (
	"slices"
	"strings"
	"time"
)

// Access is whether a caller may act on one row. The set is closed.
type Access uint8

// The access outcomes.
const (
	// AccessAllowed means the row exists, is not soft-deleted and is not locked.
	AccessAllowed Access = iota + 1
	// AccessMissing means there is no row, or it is soft-deleted: the caller sees 404.
	AccessMissing
	// AccessLocked means the row needs a paid plan: the caller sees 402.
	AccessLocked
)

// Accesses lists every Access value.
func Accesses() []Access { return []Access{AccessAllowed, AccessMissing, AccessLocked} }

// Admit decides access to one row. Missing wins over locked: a soft-deleted locked row is
// reported as not found, never as payable.
func Admit(found bool, f Fields) Access {
	switch {
	case !found, f.Deleted():
		return AccessMissing
	case f.Locked():
		return AccessLocked
	default:
		return AccessAllowed
	}
}

// AffectsReminder reports whether a write touches a field the client's scheduled reminder
// was armed from: the lifecycle, the due time or the title. Only such a write resends it.
func AffectsReminder(patch Fields) bool {
	for _, name := range []string{FieldCompleted, FieldStatus, FieldDeleted, FieldDueAt, FieldDescription} {
		if _, present := patch[name]; present {
			return true
		}
	}
	return false
}

// Reminder is what the client must do with its scheduled reminder for one task.
type Reminder struct {
	// Schedule is true to (re)arm the reminder, false to cancel it.
	Schedule    bool
	Description string
	DueAt       time.Time
}

// ReminderFor decides the reminder from a row's state: only an open, undeleted task with a
// due time is scheduled; completed, cancelled, superseded, deleted and undated tasks cancel.
// A nil row (the task is gone) cancels.
func ReminderFor(f Fields) Reminder {
	due, dated := f.Instant(FieldDueAt)
	status, hasStatus := f[FieldStatus].(string)
	open := !Truthy(f[FieldCompleted]) && !f.Deleted() && (!hasStatus || status == StatusActive)
	if !dated || !open {
		return Reminder{}
	}
	return Reminder{Schedule: true, Description: f.Text(FieldDescription), DueAt: due}
}

// Effect names one derived store the effects job reconciles after a write. The set is closed.
type Effect string

// The effects.
const (
	EffectVector          Effect = "vector"
	EffectReminder        Effect = "reminder"
	EffectTaskSync        Effect = "task_sync"
	EffectProactivity     Effect = "proactivity"
	EffectFollowup        Effect = "followup"
	EffectDream           Effect = "dream"
	EffectShareCompletion Effect = "share_completion"
)

// Effects lists every Effect value.
func Effects() []Effect {
	return []Effect{
		EffectVector, EffectReminder, EffectTaskSync, EffectProactivity, EffectFollowup, EffectDream,
		EffectShareCompletion,
	}
}

// Mutation names the kind of write a route makes. The set is closed.
type Mutation uint8

// The mutations.
const (
	MutationCreate Mutation = iota + 1
	MutationCreateBatch
	MutationUpdate
	MutationToggle
	MutationDelete
	MutationDeleteConversation
	MutationReorder
	MutationSync
	MutationAcceptShare
)

// Mutations lists every Mutation value.
func Mutations() []Mutation {
	return []Mutation{
		MutationCreate, MutationCreateBatch, MutationUpdate, MutationToggle, MutationDelete,
		MutationDeleteConversation, MutationReorder, MutationSync, MutationAcceptShare,
	}
}

// EffectsOf is the set of derived stores a mutation may leave stale, and therefore what its
// job reconciles. The job derives every effect from the stored row, so naming a store whose
// state turns out unchanged costs a read and nothing else.
func EffectsOf(m Mutation) []Effect {
	switch m {
	case MutationCreate:
		return []Effect{EffectVector, EffectReminder, EffectTaskSync, EffectDream}
	case MutationCreateBatch, MutationAcceptShare:
		return []Effect{EffectVector, EffectReminder, EffectDream}
	case MutationUpdate, MutationSync:
		return []Effect{EffectVector, EffectReminder, EffectFollowup, EffectDream}
	case MutationToggle:
		return []Effect{EffectReminder, EffectFollowup, EffectDream, EffectShareCompletion}
	case MutationDelete:
		return []Effect{EffectVector, EffectReminder, EffectProactivity}
	case MutationDeleteConversation:
		return []Effect{EffectVector, EffectProactivity}
	case MutationReorder:
		return nil
	default:
		return nil
	}
}

// Receipt is the outcome of a batch mutation.
type Receipt struct {
	Updated, Missing, Noop, Locked []string
}

// Detailed reports whether the receipt carries anything beyond a count. A fully successful
// batch answers with the short legacy body; the id lists appear only when some id was
// missing, a no-op or locked.
func (r Receipt) Detailed() bool {
	return len(r.Missing) > 0 || len(r.Noop) > 0 || len(r.Locked) > 0
}

// SortedLocked returns the locked ids in ascending order, as the response lists them.
func (r Receipt) SortedLocked() []string {
	out := slices.Clone(r.Locked)
	slices.Sort(out)
	return out
}

// Client classes of a list caller. The set is closed; it is a metric label.
const (
	ClientStaleWindows = "stale_windows"
	ClientWindows      = "windows"
	ClientOther        = "other"
)

// ClassifyClient names the list caller from its User-Agent. Only the exact product token
// omi-windows/1.0.0 is the stale hot-loop build; any other omi-windows build is "windows";
// an unknown or absent agent is "other" and is never throttled or refused.
func ClassifyClient(userAgent string) string {
	const product = "omi-windows/"
	const stale = product + "1.0.0"
	for rest, offset := userAgent, 0; ; {
		i := strings.Index(rest, stale)
		if i < 0 {
			break
		}
		start, end := offset+i, offset+i+len(stale)
		if boundary(userAgent, start-1) && boundary(userAgent, end) {
			return ClientStaleWindows
		}
		rest, offset = userAgent[start+1:], start+1
	}
	if strings.Contains(userAgent, product) {
		return ClientWindows
	}
	return ClientOther
}

// boundary reports whether position i of s is outside s or holds a non-word character.
func boundary(s string, i int) bool {
	if i < 0 || i >= len(s) {
		return true
	}
	c := s[i]
	word := c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '_'
	return !word
}

// IfNoneMatch reports whether an If-None-Match header matches the entity tag, by weak
// comparison: * matches anything and a W/ prefix on either side is ignored.
func IfNoneMatch(header, etag string) bool {
	if header == "" {
		return false
	}
	want := strings.TrimPrefix(etag, "W/")
	for candidate := range strings.SplitSeq(header, ",") {
		candidate = strings.TrimSpace(candidate)
		if candidate == "*" || strings.TrimPrefix(candidate, "W/") == want {
			return true
		}
	}
	return false
}

// ShareVerdict is whether a share can be accepted. The set is closed.
type ShareVerdict uint8

// The share verdicts.
const (
	// ShareAcceptable means at least one shared task exists and is not locked.
	ShareAcceptable ShareVerdict = iota + 1
	// ShareGone means every shared task was deleted: 404.
	ShareGone
	// ShareLocked means the tasks exist but all need a paid plan: 402.
	ShareLocked
)

// ShareVerdicts lists every ShareVerdict value.
func ShareVerdicts() []ShareVerdict { return []ShareVerdict{ShareAcceptable, ShareGone, ShareLocked} }

// JudgeShare decides whether a share can be accepted from the sharer's rows, and which of
// them may be copied. A nil entry is a task that no longer exists.
func JudgeShare(taskIDs []string, rows []Fields) (ShareVerdict, []int) {
	var existing int
	var eligible []int
	for i := range taskIDs {
		if i >= len(rows) || rows[i] == nil || rows[i].Deleted() {
			continue
		}
		existing++
		if !rows[i].Locked() {
			eligible = append(eligible, i)
		}
	}
	switch {
	case existing == 0:
		return ShareGone, nil
	case len(eligible) == 0:
		return ShareLocked, nil
	default:
		return ShareAcceptable, eligible
	}
}

// CompletionNotice is the push a sharer gets when the recipient completes a shared task.
func CompletionNotice(recipientName, description string) (title, body string) {
	runes := []rune(description)
	if len(runes) > 60 {
		description = string(runes[:57]) + "..."
	}
	return "Task completed", recipientName + " completed: " + description
}
