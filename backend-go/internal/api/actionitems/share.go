package actionitems

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// share stores a share of 1 to 20 of the caller's own items and returns its link. Every
// item must exist, not be deleted and not be locked.
func (u unit) share(ctx context.Context, call apix.Call, taskIDs []string) (shareWire, error) {
	for _, id := range taskIDs {
		if _, err := u.requireVisible(ctx, call, id); err != nil {
			return shareWire{}, err
		}
	}
	name, err := u.p.Directory.DisplayName(ctx, call)
	if err != nil {
		return shareWire{}, err
	}
	token, err := u.p.Shares.PutShare(ctx, call, name, taskIDs)
	if err != nil { // backend/routers/action_items.py:1117-1118
		return shareWire{}, &apix.Error{Status: 500, Reason: ReasonShareNotCreated, Detail: "Failed to create share link"}
	}
	return shareWire{URL: u.cfg.ShareBaseURL + "/tasks/" + token, Token: token}, nil
}

func errShareLocked() *apix.Error {
	return &apix.Error{Status: 402, Reason: ReasonShareLocked, Detail: "All shared tasks are locked. A paid plan is required."}
}

// lookup reads a share by token.
func (u unit) lookup(ctx context.Context, call apix.Call, token string) (Share, error) {
	share, found := u.p.Shares.GetShare(ctx, call, token)
	if !found {
		return Share{}, errShareNotFound()
	}
	return share, nil
}

// granted reads the sharer's rows a share names.
func (u unit) granted(ctx context.Context, call apix.Call, token string, share Share) ([]rules.Fields, error) {
	rows, err := u.p.Shares.ReadGranted(ctx, call, token, share)
	if errors.Is(err, ErrSharerDeleting) {
		return nil, errShareNotFound()
	}
	if errors.Is(err, ErrGrantReadUnavailable) {
		return nil, errShareReadUnavailable()
	}
	return rows, known(err)
}

// shared is the public preview of a share: the sharer's name, and the description and due
// time of each shared task that still exists and is not locked. Nothing else of a task, and
// nothing that identifies the sharer's account, is in the response.
func (u unit) shared(ctx context.Context, call apix.Call, token string) (sharedWire, error) {
	share, err := u.lookup(ctx, call, token)
	if err != nil {
		return sharedWire{}, err
	}
	rows, err := u.granted(ctx, call, token, share)
	if err != nil {
		return sharedWire{}, err
	}
	tasks := make([]sharedTaskWire, 0, len(rows))
	for _, row := range rows {
		if rules.Admit(row != nil, row) != rules.AccessAllowed {
			continue
		}
		task := sharedTaskWire{Description: row.Text(rules.FieldDescription)}
		if due, dated := rules.Normalize(row).Instant(rules.FieldDueAt); dated {
			task.DueAt = stampOf(&due)
		}
		tasks = append(tasks, task)
	}
	// Departure AI-5 (docs/ports/actionitems/DESIGN.md): Python answers an empty list.
	if len(tasks) == 0 {
		if verdict, _ := rules.JudgeShare(share.TaskIDs, rows); verdict == rules.ShareLocked {
			return sharedWire{}, errShareLocked()
		}
		return sharedWire{}, errShareNotFound()
	}
	return sharedWire{SenderName: share.DisplayName, Tasks: tasks, Count: len(tasks)}, nil
}

// accept copies the shared tasks into the caller's list, once per caller and share. The
// acceptance is marked before the copy and unmarked when the copy fails, so a failed accept
// can be retried and a successful one cannot be repeated.
func (u unit) accept(ctx context.Context, call apix.Call, token string) (acceptedWire, error) {
	share, err := u.lookup(ctx, call, token)
	if err != nil {
		return acceptedWire{}, err
	}
	if share.UID == call.Tenant() { // backend/routers/action_items.py:1159-1160
		return acceptedWire{}, &apix.Error{Status: 400, Reason: ReasonShareOwn, Detail: "Cannot accept your own shared tasks"}
	}
	rows, err := u.granted(ctx, call, token, share)
	if err != nil {
		return acceptedWire{}, err
	}
	verdict, eligible := rules.JudgeShare(share.TaskIDs, rows)
	if verdict == rules.ShareGone { // :1173-1174
		return acceptedWire{}, &apix.Error{Status: 404, Reason: ReasonShareGone, Detail: "Shared tasks were deleted or not found"}
	}
	if verdict == rules.ShareLocked { // :1175-1176
		return acceptedWire{}, errShareLocked()
	}
	first, err := u.p.Shares.AcceptShare(ctx, call, token)
	if err != nil {
		return acceptedWire{}, errShareUnavailable()
	}
	if !first { // :1182-1183
		return acceptedWire{}, &apix.Error{Status: 409, Reason: ReasonShareAccepted, Detail: "You have already accepted this share"}
	}
	// Recheck the originally eligible rows after claiming the token. A
	// concurrent deletion or lock must not be copied from the first read.
	rows, err = u.granted(ctx, call, token, share)
	if err == nil {
		eligible = slices.DeleteFunc(eligible, func(i int) bool {
			return i >= len(rows) || rules.Admit(rows[i] != nil, rows[i]) != rules.AccessAllowed
		})
		if len(eligible) == 0 {
			err = &apix.Error{Status: 402, Reason: ReasonShareLocked, Detail: "Shared tasks are no longer available."}
		}
	}
	if err != nil {
		return acceptedWire{}, errors.Join(err, u.p.Shares.UndoAcceptShare(ctx, call, token))
	}
	created, err := u.p.Writer.Create(ctx, call, CreateOrder{
		Mutation: rules.MutationAcceptShare, Count: len(eligible), Now: u.cfg.Clock.Now(),
		Build: func(stamp rules.Stamp) []rules.Fields {
			return buildSharedCopies(rows, eligible, token, share, stamp)
		},
	})
	if err != nil {
		// Nothing was copied: all rows commit in one transaction or none do.
		refused := known(err)
		if undoErr := u.p.Shares.UndoAcceptShare(ctx, call, token); undoErr != nil {
			return acceptedWire{}, errors.Join(refused, undoErr)
		}
		return acceptedWire{}, refused
	}
	ids := make([]string, 0, len(created.Rows))
	for _, row := range created.Rows {
		ids = append(ids, row.ID)
	}
	return acceptedWire{Created: ids, Count: len(ids)}, nil
}

func buildSharedCopies(rows []rules.Fields, eligible []int, token string, share Share, stamp rules.Stamp) []rules.Fields {
	out := make([]rules.Fields, 0, len(eligible))
	for _, i := range eligible {
		row := rules.Normalize(rows[i])
		copied := rules.SharedCopy{
			Description: row.Text(rules.FieldDescription), Token: token, SenderUID: share.UID,
			SenderName: share.DisplayName, OriginalTaskID: share.TaskIDs[i],
		}
		if due, dated := row.Instant(rules.FieldDueAt); dated {
			copied.DueAt = &due
		}
		out = append(out, rules.SharedCopyFields(copied, stamp))
	}
	return out
}
