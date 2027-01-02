package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Disconnect at the gateway or ledger boundary. Replay the Python writes and
// read counts for the entire reply, a stream prefix, and repeated usage frames.
func TestDesktopDisconnect(t *testing.T) {
	t.Parallel()
	host := desktopStores(t)
	var rows []chatVector
	desktopRecording(t, "chat", &rows)
	cases := 0
	for _, row := range rows {
		if row.Disconnect == nil {
			continue
		}
		cases++
		t.Run(row.Name, func(t *testing.T) {
			t.Parallel()
			replayOne(t, host, leaseRedis(t), row.Case, "/v2/chat/completions", "desktop-chat-"+row.Name, row.mountDisconnect(true), nil)
		})
	}
	if cases != 3 {
		t.Fatalf("disconnect cases %d", cases)
	}
}

type disconnectCharges struct {
	Questions int `json:"questions"`
	Tokens    int `json:"tokens"`
}

type disconnectMeter struct {
	chatextras.ManagedStore
	cancel context.CancelFunc
	step   string
	got    disconnectCharges
}

func (d *disconnectMeter) Question(ctx context.Context, c apix.Call, id string, platform *string, plan string) error {
	d.got.Questions++
	if d.step == "stream-4" {
		d.cancel()
	}
	return d.ManagedStore.Question(ctx, c, id, platform, plan)
}
func (d *disconnectMeter) Tokens(ctx context.Context, c apix.Call, u chatextras.ChatUsage) error {
	d.got.Tokens++
	if d.step == "stream-2" {
		d.cancel()
	}
	return d.ManagedStore.Tokens(ctx, c, u)
}

func disconnectHandler(ctx context.Context, handle apix.HandlerFunc) apix.HandlerFunc {
	return func(_ context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		out, err := handle(ctx, apix.AccountingCall(ctx, c), in)
		if stream := out.StreamWithCall; stream != nil {
			out.StreamWithCall = func(_ context.Context, live apix.Call, w apix.StreamWriter) error {
				return stream(ctx, apix.AccountingCall(ctx, live), w)
			}
		}
		return out, err
	}
}
