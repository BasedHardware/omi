package apidreplay

import (
	"crypto/sha256"
	"strconv"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestOwnerPeopleWrites(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "owner-people-writes"), ownerWrites)
}
func TestOwnerRecapWrites(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "owner-recap-writes"), ownerWrites)
}

func ownerWrites(t *testing.T, e env) apix.Unit {
	t.Helper()
	// Four seeded UUIDs precede the person ID in Python.
	gen := sha256.Sum256([]byte("parity-id:" + strconv.Itoa(e.IDSeed) + ":5"))
	gen[6] = gen[6]&0x0f | 0x40
	gen[8] = gen[8]&0x3f | 0x80
	s := usercontentstore.New(e.Docs, e.Redis, e.Clock, func() string { return uuid.UUID(gen[:16]).String() })
	s.PersonView = speakerstore.ReadPerson
	s.ProjectLearning = replayMetadata(e).ProjectLearning
	u := usercontent.Unit(s.Ports(), e.Clock)
	extra := usercontentstore.NewSliceB(s, usercontentstore.SliceBConfig{ShareIndex: usercontentstore.RedisRecapShareIndex{Cache: e.Redis}})
	v := usercontent.SliceBUnit(extra, extra)
	u.Routes = append(u.Routes, v.Routes...)
	u.Reasons = append(u.Reasons, "account_gate_busy", "invalid_webhook_url")
	return u
}
