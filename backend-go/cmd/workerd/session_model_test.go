package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type recordingModel struct {
	*notesQueue
	want      map[string]bool
	gone      map[string]bool
	seen      map[session.IdempotencyKey]string
	noted     map[string][]string
	versions  map[string]time.Time
	absorbed  string
	edited    string
	charged   int
	answered  map[string]bool
	backwards bool
	fault     byte
	stale     map[session.IdempotencyKey]string
}

func runRecording(t *testing.T, trace string, full bool) string {
	t.Helper()
	f := openRecordFixture(t, nil)
	f.removeConversation("recording")
	m := &recordingModel{
		notesQueue: openNotesQueue(f),
		want:       map[string]bool{},
		gone:       map[string]bool{},
		seen:       map[session.IdempotencyKey]string{},
		noted:      map[string][]string{},
		answered:   map[string]bool{},
		stale:      map[session.IdempotencyKey]string{},
	}
	for i := range len(trace) {
		if err := m.step(trace[i]); err != nil {
			t.Logf("step %d (%c): %v", i, trace[i], err)
			return fmt.Sprintf("action %c: %v", trace[i], err)
		}
	}
	for range len(m.seen) {
		if err := m.answer('w'); err != nil {
			return err.Error()
		}
	}
	for _, word := range m.seen {
		if word != "Silent" && !m.answered[word] {
			return "not all voiced pieces settled"
		}
	}
	if full && m.count("SELECT count(*) FROM cut_once WHERE is_called") != 1 {
		t.Errorf("unused cut %c", trace[0])
	}
	if failure := m.drain(); failure != "" {
		return failure
	}
	for _, action := range []byte(trace) {
		if action >= '0' && action <= '5' {
			err := m.arrive(action - '0')
			if err != nil && !errors.Is(err, session.ErrDeleted) && !errors.Is(err, queue.ErrErased) {
				return err.Error()
			}
		}
	}
	return m.drain()
}

func (m *recordingModel) drain() string {
	if err := m.step('s'); err != nil {
		return err.Error()
	}
	return m.check()
}

func (m *recordingModel) step(action byte) error {
	switch action {
	case '~':
		m.backwards = true
	case '<', '>':
		m.fault = action
	case 'a', 'b', 'w', 'e', 'n':
		return m.answer(action)
	case 'p', 's':
		if err := m.publish(); err != nil {
			return err
		}
		if action == 's' {
			return m.summary()
		}
	case 'c', 't', 'm', 'd', 'x':
		return m.change(action)
	default:
		if action >= '0' && action <= '5' {
			return m.arrive(action - '0')
		}
		return m.interrupt(action)
	}
	return nil
}

func (m *recordingModel) tenant(fn func(queue.Admitting) error) error {
	return m.queue.Tenant(m.t.Context(), m.uid, func(sc *queue.Scope) error { return fn(sc.Admitting()) })
}

func (m *recordingModel) arrive(i byte) error {
	// The second capture can step behind the first on the same phone.
	gap := 600.0
	if m.backwards {
		gap = -600
	}
	at := float64(recordCapture) + [...]float64{0, 1, 2, .5, 3, gap}[i]
	key := session.Key(m.uid, at, sha256.Sum256([]byte{i}))
	ch := session.Chunk{UID: m.uid, Key: key, CaptureStart: at, CaptureEnd: at + 1, State: session.Pending, Route: session.GPU,
		Object: session.ObjectRef{URI: "gs://fixture/clip", Generation: 1}, Metadata: []byte(`{"client_device_id":"ios_01234567","source":"omi"}`)}
	if i == 5 {
		ch.Route = session.Modulate
	}
	if i == 4 {
		ch.State, ch.Route, ch.Object = session.Silent, "", session.ObjectRef{}
	}
	for done := 0; done < 2; {
		spans := []sessionprivacy.Capture{{Start: at, End: at + 1, ChunkKey: string(key)}}
		err := m.privacy.Admit(m.t.Context(), m.uid, spans, session.CaptureGap.Seconds(), func() error {
			return m.tenant(func(a queue.Admitting) error {
				_, added, err := m.store.Admit(m.t.Context(), a, ch)
				if err != nil {
					return err
				}
				if added != (m.seen[key] == "") {
					return errors.New("admission replay")
				}
				m.seen[key] = [...]string{"Alpha", "Bravo", "Charlie", "Delta", "Silent", "Echo final"}[i]
				return nil
			})
		})
		if interrupted(err) {
			continue
		}
		if err != nil {
			return err
		}
		done++
	}
	return nil
}

func recordingSpeech(word string) session.Result {
	words := fmt.Sprintf(`{"word":%q,"timestamp":[0,0.5]}`, word)
	if word == "Echo final" {
		words = `{"word":"Echo","timestamp":[0,0.25]},{"word":"final","timestamp":[0.25,0.5]}`
	}
	return session.Result{Paid: true, SpeechSeconds: .5, Payload: []byte(fmt.Sprintf(`{"audio_seconds":1,"speech_seconds":0.5,"words":[%s]}`, words))}
}

func (m *recordingModel) answer(action byte) error {
	ctx := m.t.Context()
	leases, err := m.store.Claim(ctx, session.GPU, 1, 10, time.Minute)
	if err == nil && len(leases) == 0 {
		leases, err = m.store.Claim(ctx, session.Modulate, 1, 10, time.Minute)
	}
	if interrupted(err) {
		return m.answer(action)
	}
	if err != nil || len(leases) == 0 {
		return err
	}
	key, token := leases[0].Chunk.Key, leases[0].Reservation()
	if action == 'b' {
		m.stale[key] = token
		return m.expire(key)
	}
	return m.tenant(func(a queue.Admitting) error {
		result := session.Result{Failed: action == 'e'}
		word := m.seen[key]
		if word == "" || word == "Silent" || m.answered[word] {
			return errors.New("unexpected claim")
		}
		if action == 'w' {
			result = recordingSpeech(word)
		}
		if stale := m.stale[key]; stale != "" {
			if ok, grantErr := m.store.Authorize(ctx, a, key, stale); grantErr != nil || ok {
				return errors.Join(errors.New("stale grant"), grantErr)
			}
		}
		for _, first := range []bool{true, false} {
			ok, grantErr := m.store.Authorize(ctx, a, key, token)
			if interrupted(grantErr) {
				ok, grantErr = m.store.Authorize(ctx, a, key, token)
			}
			if grantErr != nil {
				return grantErr
			}
			if ok != first {
				return errors.New("grant replay")
			}
		}
		if stale := m.stale[key]; stale != "" {
			if ok, settleErr := m.store.Settle(ctx, a, key, stale, result); ok || !errors.Is(settleErr, session.ErrLease) {
				return errors.Join(errors.New("stale result"), settleErr)
			}
		}
		if action == 'a' {
			return m.expire(key)
		}
		recovered := leases[0].Chunk.Route == session.Modulate && action == 'w'
		if recovered {
			if receiptErr := m.recoverReceipt(a, key, token, result); receiptErr != nil {
				return receiptErr
			}
		}
		for _, first := range []bool{!recovered, false} {
			changed, settleErr := m.store.Settle(ctx, a, key, token, result)
			if interrupted(settleErr) {
				changed, settleErr = m.store.Settle(ctx, a, key, token, result)
			}
			if settleErr != nil {
				return settleErr
			}
			if changed != first {
				return errors.New("settlement replay")
			}
		}
		m.answered[word] = true
		if action == 'w' {
			m.want[word] = true
			m.charged++
		}
		return nil
	})
}

// A failed reply leaves the real document committed but rolls back SQL acknowledgement.
type recordingCut struct {
	batchconv.SessionWriter
	model *recordingModel
}

func (w recordingCut) cut(when byte) bool {
	if w.model.fault != when {
		return false
	}
	w.model.fault = 0
	return true
}

func (w recordingCut) Initialize(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if w.cut('<') {
		return session.Conversation{}, context.DeadlineExceeded
	}
	got, err := w.SessionWriter.Initialize(ctx, a, row)
	if err == nil && w.cut('>') {
		return session.Conversation{}, context.DeadlineExceeded
	}
	return got, err
}

func (w recordingCut) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	if w.cut('<') {
		return context.DeadlineExceeded
	}
	err := w.SessionWriter.Flush(ctx, a, row, chunks)
	if err == nil && w.cut('>') {
		return context.DeadlineExceeded
	}
	return err
}

func (m *recordingModel) publish() error {
	ctx := m.t.Context()
	for range 12 {
		now := time.Now().Add(time.Hour)
		targets, err := m.store.PublicationTargets(ctx, now, 20)
		if err != nil || len(targets) == 0 {
			return err
		}
		for _, target := range targets {
			m.sid = target.ID
			pending := m.fault
			err = m.publishExternal(recordingCut{m.runtime.writer, m})
			if pending != 0 && m.fault == 0 && err == nil {
				return errors.New("acknowledged interrupted write")
			}
			if interrupted(err) {
				continue
			}
			if errors.Is(err, session.ErrInitializeAbsent) {
				_, err = m.pool.Exec(ctx, "UPDATE sessions SET initialize_started_at=clock_timestamp()-interval '6 minutes' WHERE session_id=$1", m.sid)
			}
			if err != nil && !errors.Is(err, context.DeadlineExceeded) {
				return err
			}
		}
	}
	return errors.New("publication did not drain")
}

func (m *recordingModel) summary() error {
	err := m.poll(3 * time.Hour)
	if interrupted(err) {
		if err = m.consume(); err != nil {
			return err
		}
		err = m.poll(3 * time.Hour)
	}
	if err != nil {
		return err
	}
	before := m.wakes.Load()
	if err = m.poll(4 * time.Hour); err != nil {
		return err
	}
	if before != m.wakes.Load() {
		return errors.New("duplicate summary")
	}
	return m.consume()
}

func (m *recordingModel) consume() error {
	ctx := m.t.Context()
	docs, err := m.db.Raw.Collection("sync_reprocess_outbox").Documents(ctx).GetAll()
	if err != nil {
		return err
	}
	for _, doc := range docs {
		data := doc.Data()
		if data["dormant"] == true {
			continue
		}
		id, ok := data["conversation_id"].(string)
		if !ok || id == "" {
			return errors.New("missing summary target")
		}
		current := m.conversation(id)
		words := m.texts(current)
		if slices.Equal(m.noted[id], words) {
			return errors.New("summary repeated for the same words")
		}
		m.noted[id] = words
		m.edit(id, map[string]any{"summary_output_present": true, "structured": map[string]any{"title": "Notes", "overview": "Written."}})
		data["dormant"], data["summary_seen"], data["due_at"], data["dispatch"] = true, true, nil, nil
		if _, err = doc.Ref.Set(ctx, data); err != nil {
			return err
		}
	}
	return nil
}

func (m *recordingModel) change(action byte) error {
	ctx := m.t.Context()
	docs, err := m.db.Raw.Collection("users").Doc(m.uid).Collection("conversations").Documents(ctx).GetAll()
	if err != nil {
		return err
	}
	for _, doc := range docs {
		id, data := doc.Ref.ID, doc.Data()
		if data["deleted"] == true || data["has_content"] != true || (m.absorbed != "" && id != "survivor") {
			continue
		}
		switch action {
		case 'c':
			m.edit(id, map[string]any{"manual_end": true, "status": "completed"})
		case 't':
			m.edited = id
			m.edit(id, map[string]any{"user_title": "Mine"})
		case 'm':
			m.absorbed = id
			m.noted["survivor"] = m.noted[id]
			data["id"] = "survivor"
			delete(data, "sync_batch_session_id")
			m.setConversation("survivor", data)
			m.edit(id, map[string]any{"deleted": true, "discarded": true, "sync_merged_into": "survivor"})
			m.gone[id] = true
		case 'd', 'x':
			for _, word := range m.texts(data) {
				delete(m.want, word)
			}
			for _, retired := range []string{id, m.absorbed} {
				if retired == "" {
					continue
				}
				m.gone[retired] = true
				m.writeTombstone(retired)
				m.edit(retired, map[string]any{"deleted": true})
				if action == 'x' {
					m.removeConversation(retired)
				}
				for done := 0; done < 2; {
					err = m.privacy.EnqueueConversation(ctx, m.uid, retired)
					if interrupted(err) {
						continue
					}
					if err != nil {
						return err
					}
					done++
				}
			}
			for range 7 {
				if err = m.purgePass(); err != nil && !interrupted(err) {
					return err
				}
			}
		}
		return nil
	}
	return nil
}

func (m *recordingModel) check() string {
	ctx := m.t.Context()
	docs, err := m.db.Raw.Collection("users").Doc(m.uid).Collection("conversations").Documents(ctx).GetAll()
	if err != nil {
		return err.Error()
	}
	versions := map[string]time.Time{}
	var got, want []string
	for _, doc := range docs {
		data := doc.Data()
		versions[doc.Ref.ID] = doc.UpdateTime
		if data["deleted"] == true {
			continue
		}
		if m.edited == doc.Ref.ID && data["user_title"] != "Mine" {
			return "title changed"
		}
		if m.gone[doc.Ref.ID] {
			return "retired conversation returned"
		}
		if data["transcript_segments"] != nil {
			words := m.texts(data)
			if len(words) > 1 && slices.Contains(words, "Echo final") {
				return "second recording mixed into first"
			}
			if !slices.Equal(m.noted[doc.Ref.ID], words) {
				return "summary missed latest words"
			}
			got = append(got, words...)
		}
	}
	if m.edited != "" && !m.gone[m.edited] && versions[m.edited].IsZero() {
		return "edited document missing"
	}
	if m.versions != nil && !maps.Equal(versions, m.versions) {
		return "idle sweep rewrote a conversation"
	}
	m.versions = versions
	for word := range m.want {
		want = append(want, word)
	}
	slices.Sort(got)
	slices.Sort(want)
	if !slices.Equal(got, want) {
		m.t.Logf("got %v want %v", got, want)
		return "transcript mismatch"
	}
	var paid int
	var seconds float64
	if err = m.pool.QueryRow(ctx, "SELECT COALESCE(sum(paid_calls),0),COALESCE(sum(speech_seconds),0) FROM owner_usage").Scan(&paid, &seconds); err != nil {
		return err.Error()
	}
	months, _, _, err := m.store.OwnerSpeech(ctx, m.uid)
	if err != nil {
		return err.Error()
	}
	var billed float64
	for _, v := range months {
		billed += v
	}
	if paid != m.charged || seconds != float64(m.charged)/2 || billed != seconds {
		return "meter mismatch"
	}
	if m.count(`SELECT count(*) FROM sessions WHERE deleted_at IS NULL AND empty_at IS NULL AND
		(dirty_since IS NOT NULL OR revision<>flushed OR conversation_id IS NULL OR summary_at IS NULL)`) != 0 ||
		m.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 0 ||
		m.count("SELECT count(*) FROM session_chunks WHERE state IN ('pending','reserved')") != 0 {
		return "undrained session"
	}
	return ""
}
