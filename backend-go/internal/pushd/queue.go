package pushd

import (
	"encoding/json"
	"sync"
	"time"
)

// Queue names match the `queue` label of Python's pusher_queue_drops_total.
const (
	QueueTranscript    = "transcript"
	QueueSpeaker       = "speaker_sample"
	QueueAudioBytes    = "audio_bytes"
	QueueAppBuffer     = "audio_app_buffer"
	QueueWebhookBuffer = "audio_webhook_buffer"
)

// Per-connection bounds, copied from backend/routers/pusher.py and utils/pusher_protocol.py.
const (
	TranscriptQueueMax = 50
	SpeakerQueueMax    = 100
	AudioBytesQueueMax = 20
	// OptionalAudioMaxBytes bounds every byte held for audio apps and the developer audio
	// webhook on one connection, queued or still buffering.
	OptionalAudioMaxBytes = 8 * 1024 * 1024
)

// Observer receives bounded-queue drops. Names are the Queue* constants; bytes may be zero.
type Observer interface {
	Dropped(queue string, bytes int)
}

// Ring is a mutex-guarded FIFO that drops its oldest item when full, like a Python
// deque(maxlen=n) fed through append_bounded.
type Ring[T any] struct {
	mu    sync.Mutex
	items []T
	limit int
	name  string
	obs   Observer
}

// NewRing returns an empty ring of at most limit items.
func NewRing[T any](limit int, name string, obs Observer) *Ring[T] {
	return &Ring[T]{limit: limit, name: name, obs: obs}
}

// Push appends item, dropping the oldest when the ring is full. It reports a drop.
func (r *Ring[T]) Push(item T) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	dropped := len(r.items) >= r.limit
	if dropped {
		var zero T
		r.items[0] = zero
		r.items = r.items[1:]
		r.obs.Dropped(r.name, 0)
	}
	r.items = append(r.items, item)
	return dropped
}

// Drain removes and returns every queued item in arrival order.
func (r *Ring[T]) Drain() []T {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := r.items
	r.items = nil
	return out
}

// Len is the number of queued items.
func (r *Ring[T]) Len() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.items)
}

// TranscriptItem is one queued opcode-102 dispatch. MemoryID is the frame's memory_id or,
// when absent, the session's conversation id at enqueue time; empty means None.
type TranscriptItem struct {
	RequestID string
	Segments  []json.RawMessage
	MemoryID  string
}

// SpeakerItem is one queued opcode-105 request.
type SpeakerItem struct {
	PersonID       string
	ConversationID string
	SegmentIDs     []string
	QueuedAt       time.Time
}

// SpeakerSampleMinAge is how long a request waits before learning, so the segments it
// names have been persisted.
const SpeakerSampleMinAge = 120 * time.Second

// TakeReadySpeakers removes the requests at least SpeakerSampleMinAge old, or every
// request when the session is shutting down, keeping the rest in order.
func TakeReadySpeakers(r *Ring[SpeakerItem], now time.Time, shutdown bool) []SpeakerItem {
	r.mu.Lock()
	defer r.mu.Unlock()
	var ready, pending []SpeakerItem
	for _, item := range r.items {
		if shutdown || now.Sub(item.QueuedAt) >= SpeakerSampleMinAge {
			ready = append(ready, item)
		} else {
			pending = append(pending, item)
		}
	}
	r.items = pending
	return ready
}

// AudioKind names the optional consumer of an audio item. The set is closed.
type AudioKind uint8

// Optional audio consumers.
const (
	AudioApp AudioKind = iota + 1
	AudioWebhook
)

// AudioItem is one queued batch for an audio-bytes app trigger or the developer webhook.
// Its bytes stay reserved in the connection budget until the consumer calls Release.
type AudioItem struct {
	Kind       AudioKind
	SampleRate int
	Data       []byte
}

// OptionalAudio is the per-connection budget and queue shared by the receive loop and the
// audio-bytes consumer. It never blocks or fails the producer: when short of budget it
// evicts the oldest queued item, then drops the new bytes (extend_optional).
type OptionalAudio struct {
	mu    sync.Mutex
	used  int
	limit int
	queue []AudioItem
	obs   Observer
	ready chan struct{}
}

// NewOptionalAudio returns an empty budget of OptionalAudioMaxBytes.
func NewOptionalAudio(obs Observer) *OptionalAudio {
	return &OptionalAudio{limit: OptionalAudioMaxBytes, obs: obs, ready: make(chan struct{}, 1)}
}

// Ready receives a token whenever an item is queued, so the consumer wakes at once.
func (a *OptionalAudio) Ready() <-chan struct{} { return a.ready }

// reserve holds n bytes for a buffer named name, evicting queued items while short.
func (a *OptionalAudio) reserve(n int, name string) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	for a.used+n > a.limit {
		if len(a.queue) == 0 {
			a.obs.Dropped(name, n)
			return false
		}
		a.evictOldest(QueueAudioBytes)
	}
	a.used += n
	return true
}

func (a *OptionalAudio) evictOldest(name string) {
	removed := a.queue[0]
	a.queue[0] = AudioItem{}
	a.queue = a.queue[1:]
	a.used = max(0, a.used-len(removed.Data))
	a.obs.Dropped(name, len(removed.Data))
}

// enqueue queues an item whose bytes are already reserved, evicting while full.
func (a *OptionalAudio) enqueue(item AudioItem) {
	a.mu.Lock()
	for len(a.queue) >= AudioBytesQueueMax {
		a.evictOldest(QueueAudioBytes)
	}
	a.queue = append(a.queue, item)
	a.mu.Unlock()
	select {
	case a.ready <- struct{}{}:
	default:
	}
}

// Take removes every queued item. The caller releases each item's bytes once handled.
func (a *OptionalAudio) Take() []AudioItem {
	a.mu.Lock()
	defer a.mu.Unlock()
	out := a.queue
	a.queue = nil
	return out
}

// Release returns n bytes to the budget.
func (a *OptionalAudio) Release(n int) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.used = max(0, a.used-n)
}

// Used is the number of reserved bytes, for tests and gauges.
func (a *OptionalAudio) Used() int {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.used
}

// Len is the number of queued items.
func (a *OptionalAudio) Len() int {
	a.mu.Lock()
	defer a.mu.Unlock()
	return len(a.queue)
}

// FlushBytes is optional_flush_bytes: the buffered size at which an optional consumer's
// batch is queued, capped at a quarter of the budget so a long interval cannot strand it.
func FlushBytes(sampleRate, seconds int) int {
	return max(1, min(sampleRate*seconds*2, OptionalAudioMaxBytes/4))
}
