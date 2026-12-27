// Package pushdlearn sends delivery hints to Python's speaker-learning ledger.
package pushdlearn

import (
	"container/list"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/googleapi"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const (
	queue           = "speaker-learning"
	path            = "/v1/speaker-learning-jobs/run"
	projectionDelay = 5 * time.Second
	maxPending      = 4096
	maxPayload      = 32 * 1024
)

var (
	component  = regexp.MustCompile(`^[a-z][a-z0-9-]*$`)
	errPayload = errors.New("pushd speaker learning: invalid task payload")
	errCreate  = errors.New("pushd speaker learning: task create failed")
)

// Config binds creates to the project, location and dedicated receiver.
type Config struct {
	Project, Location, Handler, Invoker string
}

// Valid checks that the task target is the exact HTTPS speaker learning route.
func (c Config) Valid() bool {
	u, err := url.Parse(c.Handler)
	return err == nil && u.Scheme == "https" && u.Hostname() != "" && u.Path == path &&
		u.EscapedPath() == path && u.RawQuery == "" && u.Fragment == "" && u.User == nil &&
		component.MatchString(c.Project) && component.MatchString(c.Location) && c.Invoker != ""
}

// Observe receives task outcomes that contain no identifiers or remote error text.
type Observe func(kind, result string)

// Tasks creates unnamed learning and projection wake tasks.
type Tasks struct {
	cfg     Config
	client  *cloudtasks.Service
	clock   clock.Clock
	observe Observe

	mu      sync.Mutex
	pending map[projectionKey]pendingRetry
	order   list.List
}

type projectionKey struct{ uid, conversation string }
type pendingRetry struct {
	due  time.Time
	elem *list.Element
}

// New constructs a sender from a validated config and an authenticated client.
func New(cfg Config, client *cloudtasks.Service, clk clock.Clock, observe Observe) *Tasks {
	return &Tasks{cfg: cfg, client: client, clock: clk, observe: observe, pending: make(map[projectionKey]pendingRetry)}
}

type payload struct {
	Version      int      `json:"v"`
	Kind         string   `json:"kind"`
	UID          string   `json:"uid"`
	Conversation string   `json:"conversation_id"`
	Person       string   `json:"person_id,omitempty"`
	Segments     []string `json:"segment_ids,omitempty"`
	SampleRate   int      `json:"sample_rate,omitempty"`
}

// Learn hands an accepted opcode-105 request to the delayed queue.
func (t *Tasks) Learn(ctx context.Context, uid string, sampleRate int, item pushd.SpeakerItem) error {
	p := payload{Version: 1, Kind: "learn", UID: uid, Conversation: item.ConversationID,
		Person: item.PersonID, Segments: item.SegmentIDs, SampleRate: sampleRate}
	return t.send(ctx, p, t.clock.Now().Add(pushd.SpeakerSampleMinAge))
}

// ProjectionApplied must be called after the C4 projection commit makes audio readable.
// Only a confirmed future dispatch can cover a later refresh. A failed create can
// never suppress a refresh. Concurrent creates can duplicate hints, which the ledger handles.
func (t *Tasks) ProjectionApplied(ctx context.Context, uid, conversation string) error {
	key := projectionKey{uid, conversation}
	now := t.clock.Now()
	if t.covered(key, now) {
		t.observe("retry", "coalesced")
		return nil
	}
	due := now.Add(projectionDelay)
	if err := t.send(ctx, payload{Version: 1, Kind: "retry", UID: uid, Conversation: conversation}, due); err != nil {
		return err
	}
	t.remember(key, due)
	return nil
}

func (t *Tasks) covered(key projectionKey, now time.Time) bool {
	t.mu.Lock()
	defer t.mu.Unlock()
	if item, ok := t.pending[key]; ok && item.due.After(now) {
		t.order.MoveToFront(item.elem)
		return true
	}
	return false
}

func (t *Tasks) remember(key projectionKey, due time.Time) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if item, ok := t.pending[key]; ok {
		if item.due.After(due) {
			due = item.due
		}
		t.order.Remove(item.elem)
	} else if len(t.pending) == maxPending {
		last := t.order.Back()
		if expired, ok := last.Value.(projectionKey); ok {
			delete(t.pending, expired)
		}
		t.order.Remove(last)
	}
	t.pending[key] = pendingRetry{due: due, elem: t.order.PushFront(key)}
}

func (t *Tasks) send(ctx context.Context, p payload, due time.Time) error {
	if !p.valid() {
		t.observe(p.Kind, "dropped")
		return errPayload
	}
	body, err := json.Marshal(p)
	if err != nil || len(body) > maxPayload {
		t.observe(p.Kind, "dropped")
		return errPayload
	}
	parent := "projects/" + t.cfg.Project + "/locations/" + t.cfg.Location + "/queues/" + queue
	request := &cloudtasks.CreateTaskRequest{Task: &cloudtasks.Task{
		ScheduleTime:     due.UTC().Format(time.RFC3339Nano),
		DispatchDeadline: "120s",
		HttpRequest: &cloudtasks.HttpRequest{
			Url: t.cfg.Handler, HttpMethod: http.MethodPost,
			Headers:   map[string]string{"Content-Type": "application/json"},
			Body:      base64.StdEncoding.EncodeToString(body),
			OidcToken: &cloudtasks.OidcToken{Audience: t.cfg.Handler, ServiceAccountEmail: t.cfg.Invoker},
		},
	}}
	// A lost response may result in another unnamed task. Teaching deduplication
	// belongs to the ledger, which knows the assignment generation.
	for _, delay := range []time.Duration{0, time.Second, 2 * time.Second, 4 * time.Second} {
		if delay != 0 {
			select {
			case <-ctx.Done():
				t.observe(p.Kind, "dropped")
				return errCreate
			case <-t.clock.After(delay):
			}
		}
		attempt, cancel := context.WithTimeout(ctx, 2*time.Second)
		_, err := t.client.Projects.Locations.Queues.Tasks.Create(parent, request).Context(attempt).Do()
		cancel()
		if err == nil {
			t.observe(p.Kind, "created")
			return nil
		}
		if apiErr, ok := errors.AsType[*googleapi.Error](err); ok && apiErr.Code < 500 &&
			apiErr.Code != http.StatusTooManyRequests && apiErr.Code != http.StatusRequestTimeout {
			break
		}
	}
	t.observe(p.Kind, "dropped")
	return errCreate
}

// The receiver applies this byte limit to document IDs, including retry subjects.
func validSubject(id string) bool {
	return strings.TrimSpace(id) != "" && id != "." && id != ".." && !strings.Contains(id, "/") && len(id) <= 1500
}

func (p payload) valid() bool {
	if !validSubject(p.UID) || !validSubject(p.Conversation) {
		return false
	}
	if p.Kind == "retry" {
		return true
	}
	if !validSubject(p.Person) || p.SampleRate < 8000 || p.SampleRate > 48000 || len(p.Segments) == 0 || len(p.Segments) > 200 {
		return false
	}
	for _, id := range p.Segments {
		if len(id) == 0 || len(id) > 128 {
			return false
		}
	}
	return true
}
