package conversationviews

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/detailread"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// sharedDetail reads the current card and all of its parts under the share
// owner's fence. An owner history cutoff does not revoke a public link.
func (s *Store) sharedDetail(ctx context.Context, tx docstore.TenantReadTx, owner, id string) (Detail, error) {
	ctx, cancel, b := s.viewContext(ctx)
	defer cancel()
	if err := b.charge(1); err != nil {
		return Detail{}, ErrUnsupported
	}
	src := convstore.New(tx, owner, &b.Budget)
	stored, found, err := src.Get(id)
	if err != nil {
		return Detail{}, ErrUnsupported
	}
	f := stored.Fields
	if !found || f["id"] != id || f["deleted"] == true || f["recording"] == true || f["sync_merged_into"] != nil && f["sync_merged_into"] != "" {
		return Detail{}, ErrMissing
	}
	marked, err := src.Tombstoned(id)
	if err != nil {
		return Detail{}, ErrUnsupported
	}
	cards := disclosure.New(speechReader{tx, b, pageMarkers{}}, owner)
	if marked || f["visibility"] != "public" && f["visibility"] != "shared" {
		return Detail{}, ErrMissing
	}
	allowed, err := cards.PairingAllows(f)
	if err != nil {
		return Detail{}, ErrUnsupported
	}
	if !allowed {
		return Detail{}, ErrMissing
	}
	if actual, present := f["owner_uid"]; present && actual != owner || f["is_locked"] == true {
		return Detail{}, ErrMissing
	}
	return s.sharedCard(ctx, tx, owner, stored, cards, b)
}

func (s *Store) sharedCard(ctx context.Context, tx docstore.TenantReadTx, owner string, stored readmodel.Stored, cards *disclosure.Cards, b *viewBudget) (Detail, error) {
	f, id := stored.Fields, stored.ID
	if m, ok := f["transcript_segments"].(map[string]any); ok && m["format"] == multipartFormat && m["conversation_id"] != id {
		return Detail{}, ErrUnsupported
	}
	var spent error
	decoded := storedcodec.Transcript(s.codec, owner, f, s.parts(ctx, tx, id, &b.Budget, &spent))
	if spent != nil {
		return Detail{}, spent
	}
	if decoded.Outcome == "empty" || decoded.Outcome == "dropped" {
		return Detail{}, ErrUnsupported
	}
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
	}
	now := b.clk.Now()
	facts := rowfacts.New(tx, owner, s.codec, b.clk, nil, &b.Budget)
	row, ok, err := rowprep.Prepare(stored, decoded, owner, s.codec, reveal, facts, now)
	if err != nil || !ok {
		return Detail{}, ErrUnsupported
	}
	card, err := cards.WithClaimedSources().Shared(detailread.PresentSharedNote(row))
	if errors.Is(err, disclosure.ErrHidden) {
		return Detail{}, ErrMissing
	}
	if err != nil {
		return Detail{}, ErrUnsupported
	}
	if err := homeproject.CardHold(card, now, s.cardConfig()); err != nil {
		return Detail{}, ErrUnsupported
	}
	return s.projectShared(tx, owner, card, stored)
}

func (s *Store) projectShared(tx docstore.TenantReadTx, owner string, card readmodel.Row, stored readmodel.Stored) (Detail, error) {
	projected, err := storedProjection(card)
	if err != nil {
		return Detail{}, err
	}
	// rowprep has already opened and corrected these segments. Never restore
	// the original transcript or summary after the public source check.
	projected.Compressed = false
	if projected.Protection == "enhanced" {
		turns, ok := projected.Transcript.([]any)
		if !ok && projected.Transcript != nil {
			return Detail{}, ErrUnsupported
		}
		projected.Transcript = openedEnhancedParts(turns)
	}
	detail, err := s.projectFields(owner, projected, stored.UpdateTime)
	if err != nil {
		return Detail{}, err
	}
	if note, ok := card["structured"].(map[string]any); ok {
		_, detail.HasMeetingType = note["meeting_type"]
		if meeting, ok := note["meeting_type"].(string); ok {
			detail.MeetingType = &meeting
		}
		if people, ok := note["participants"].([]any); ok {
			detail.Participants = people
		}
	}
	for i := range detail.Segments {
		if id := detail.Segments[i].ID; id == nil || *id == "" {
			detail.Segments[i].ID = new(rowprep.LegacySegmentID(detail.ID, i))
		}
	}
	detail.SharedPeople, err = sharedPeople(tx, detail.Segments)
	return detail, err
}

func sharedPeople(tx docstore.TenantReadTx, lines []Segment) ([]conversations.SharedPerson, error) {
	var ids []string
	seen := make(map[string]bool)
	for _, line := range lines {
		if line.PersonID != nil && *line.PersonID != "" && !seen[*line.PersonID] {
			seen[*line.PersonID] = true
			ids = append(ids, *line.PersonID)
		}
	}
	if len(ids) == 0 {
		return nil, nil
	}
	people, err := tx.GetMasked("people", ids, []string{"id", "name"})
	if err != nil {
		return nil, err
	}
	var out []conversations.SharedPerson
	for i, person := range people {
		name, ok := person.Fields["name"].(string)
		if person.Exists && ok && (person.Fields["id"] == nil || person.Fields["id"] == ids[i]) {
			out = append(out, conversations.SharedPerson{ID: ids[i], Name: name})
		}
	}
	return out, nil
}
