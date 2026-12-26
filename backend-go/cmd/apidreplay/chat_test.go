package apidreplay

import (
	"crypto/sha256"
	"fmt"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestChatSessionsPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/chat-sessions", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		codec := crypt.New("apidreplay-secret-0123456789abcdef0123")
		store := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), &codec)
		return chatsessions.Unit(store, store)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestChatDataPython(t *testing.T) {
	records := pythonRecords(t)
	mount := func(t *testing.T, e env) apix.Unit {
		t.Helper()
		thumbs := &chatsessionstore.Thumbnails{Cache: chatsessionstore.RedisURLCache{Redis: e.Redis}}
		codec := crypt.New("apidreplay-secret-0123456789abcdef0123")
		return chatsessions.Mobile(chatsessionstore.New(e.Docs, e.Clock, chatIDs(), &codec).WithThumbnails(thumbs).WithDeviceResults(e.Redis))
	}
	for _, dir := range []string{"testdata/chat-data", "testdata/chat-device", "testdata/chat-save"} {
		replay(t, dir, mount, func(deps *apitest.Deps) { deps.RecordsActivity = records })
	}
}

// parity.port_goldens.app.seed_ids draws three UUIDs before calling the route.
func chatIDs() func() string {
	n := 3
	return func() string {
		n++
		sum := sha256.Sum256(fmt.Appendf(nil, "parity-id:7:%d", n))
		id := uuid.UUID(sum[:16])
		id[6] = id[6]&15 | 64
		id[8] = id[8]&63 | 128
		return id.String()
	}
}
