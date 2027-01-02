package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/speakerpicker"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestSpeakerPicker(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "speakers-picker"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		s := &speakerstailstore.Store{Docs: e.Docs, Clock: e.Clock, Codec: crypt.New(speechTestKey)}
		speakerpicker.Bind(s, func(k string) string { return e.Variables[k] })
		s.HistoryRule = func(context.Context, apix.Call) string { return e.Variables["PICKER_HISTORY_FIXTURE"] }
		return speakerstail.Mounted(s)
	})
}
