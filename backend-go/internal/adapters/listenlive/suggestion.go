package listenlive

import (
	"context"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// Without PCM, the latest suggested end anchors the stream at receipt time.
func (r *Replay) suggestion(ctx context.Context, w soniox.Segment) (Delta, error) {
	if len(r.browser.lines) != 0 || r.browser.archive != nil || r.browser.prior != nil || !label.MatchString(w.Speaker) || w.IsUser || w.PersonID != nil || !plain(w.Text) ||
		!(w.Start >= 0 && w.Start < w.End && w.End <= 14400) {
		return Delta{}, ErrFenced
	}
	switch w.Provider {
	case "custom", "onDeviceWhisper", "localWhisper", "customLive":
	default:
		return Delta{}, ErrFenced
	}
	end := r.wall.Now().Sub(r.b.Origin).Seconds()
	fresh := segment{ID: uuid.NewString(), Provider: w.Provider, Text: w.Text, Speaker: w.Speaker, Scope: r.b.Connection + ":0", Start: end - w.End + w.Start, End: end}
	t := &transcript{lines: []segment{fresh}}
	return r.commitBrowser(ctx, fresh, t, Delta{Segments: []row{fresh.client()}}, proof{})
}
