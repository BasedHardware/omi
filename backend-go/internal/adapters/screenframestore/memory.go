package screenframestore

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// MemoryObjects is a concurrent fake for parity and emulator tests.
type MemoryObjects struct {
	mu    sync.Mutex
	bytes map[screenframes.Object][]byte
	clock clock.Clock
}

// NewMemoryObjects creates an empty object store with deterministic signing.
func NewMemoryObjects(c clock.Clock) *MemoryObjects {
	return &MemoryObjects{bytes: make(map[screenframes.Object][]byte), clock: c}
}

var errObjectAccess = errors.New("screen frame object unavailable")

func objectAccess(call apix.Call, object screenframes.Object) error {
	if err := call.Err(); err != nil {
		return err
	}
	if !screenframes.Opaque(object.Owner) || !screenframes.Opaque(object.Key) {
		return errObjectAccess
	}
	if call.Tenant() != object.Owner {
		return errObjectAccess
	}
	return nil
}

// Put creates an object or accepts a byte-identical retry.
func (m *MemoryObjects) Put(_ context.Context, call apix.Call, object screenframes.Object, data []byte) error {
	if err := objectAccess(call, object); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.put(object, data)
}

func (m *MemoryObjects) put(object screenframes.Object, data []byte) error {
	if existing, ok := m.bytes[object]; ok && !bytes.Equal(existing, data) {
		return errObjectAccess
	}
	m.bytes[object] = bytes.Clone(data)
	return nil
}

// Copy creates an immutable destination object.
func (m *MemoryObjects) Copy(_ context.Context, call apix.Call, from, to screenframes.Object) error {
	if err := objectAccess(call, from); err != nil {
		return err
	}
	if err := objectAccess(call, to); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	data, found := m.bytes[from]
	if !found {
		return errObjectAccess
	}
	return m.put(to, data)
}

// Read returns a detached copy of the owner's object.
func (m *MemoryObjects) Read(_ context.Context, call apix.Call, object screenframes.Object) ([]byte, error) {
	if err := objectAccess(call, object); err != nil {
		return nil, err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	data, found := m.bytes[object]
	if !found {
		return nil, errObjectAccess
	}
	return bytes.Clone(data), nil
}

// Delete idempotently removes the owner's object.
func (m *MemoryObjects) Delete(_ context.Context, call apix.Call, object screenframes.Object) error {
	if err := objectAccess(call, object); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	delete(m.bytes, object)
	return nil
}

// Sign returns synthetic URLs for vetted screenshot metadata.
func (m *MemoryObjects) Sign(_ context.Context, call apix.Call, object screenframes.Object) (screenframes.SignedPair, error) {
	if err := call.Err(); err != nil {
		return screenframes.SignedPair{}, err
	}
	if (call.Tenant() != "" && call.Tenant() != object.Owner) || !screenframes.Opaque(object.Owner) ||
		!screenframes.Opaque(object.Conversation) || !screenframes.Opaque(object.Key) {
		return screenframes.SignedPair{}, errObjectAccess
	}
	id := digest(strings.Join([]string{object.Owner, object.Conversation, object.Key}, "\x00"))
	stem := "https://screenshots.invalid/" + id
	expires := m.clock.Now().UTC().Add(time.Hour)
	return screenframes.SignedPair{Content: stem + ".jpg", Thumbnail: stem + "_thumb.jpg",
		ContentExpires: expires, ThumbnailExpires: expires}, nil
}
