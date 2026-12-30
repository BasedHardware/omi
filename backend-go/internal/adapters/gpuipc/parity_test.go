package gpuipc

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"net"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// This bridge is only linked into the test binary. Python owns the fake model
// and the Unix listener. No production entry point dumps an inference result.
type paritySource struct {
	checks  int
	replies []json.RawMessage
}

func (s *paritySource) Claim(ctx context.Context, u gpufeed.Unit) (context.Context, *parityLease, error) {
	return ctx, &parityLease{s, u}, nil
}

type parityLease struct {
	source *paritySource
	unit   gpufeed.Unit
}

func (l *parityLease) FetchDecrypt(context.Context) ([]byte, bool, error) {
	pcm := make([]byte, l.unit.Samples*2)
	if l.unit.ID != 2 {
		binary.LittleEndian.PutUint16(pcm, uint16(l.unit.ID))
		binary.LittleEndian.PutUint16(pcm[2:], 32768)
		binary.LittleEndian.PutUint16(pcm[4:], 32767)
	}
	return pcm, false, nil
}
func (*parityLease) Authorize(context.Context) error    { return nil }
func (*parityLease) Dispatch() gpufeed.Dispatch         { return gpufeed.Dispatch{Language: "en"} }
func (l *parityLease) RecheckGPU(context.Context) error { l.source.checks++; return nil }
func (l *parityLease) Publish(_ context.Context, r Reply) error {
	l.source.replies = append(l.source.replies, r.Result)
	return nil
}
func (*parityLease) Release() {}

func TestRealRunnerBridge(t *testing.T) {
	path := os.Getenv("GPUFEED_TEST_SOCKET")
	if path == "" {
		t.Skip("paired with test_gpufeed_real_adapter_parity.py")
	}
	ctx, stop := context.WithTimeout(t.Context(), 15*time.Second)
	defer stop()
	var clients []Client
	for range 2 {
		conn, err := (&net.Dialer{}).DialContext(ctx, "unix", path)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if err := conn.Close(); err != nil {
				t.Error(err)
			}
		})
		clients = append(clients, Client{conn, clock.System{}})
	}
	var units []gpufeed.Unit
	for i := uint64(1); i <= 5; i++ {
		units = append(units, gpufeed.Unit{ID: i, Owner: 1, Samples: 32000, Fresh: true})
	}
	s := &paritySource{}
	stats, err := Run(ctx, s, units, clients, gpufeed.DefaultLimits(), clock.System{})
	if err != nil || stats.Retired != 1 || stats.Dropped != 1 || len(s.replies) != 4 || s.checks < 7 {
		t.Fatalf("unexpected stats %+v checks=%d error=%v", stats, s.checks, err)
	}
	if err := json.NewEncoder(os.Stdout).Encode(s.replies); err != nil {
		t.Fatal(err)
	}
}
