package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

func (s sessionHTTP) recordingOffer(w http.ResponseWriter, r *http.Request, uid string) {
	var offer sessionstore.RecordingOffer
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 6<<20))
	d.DisallowUnknownFields()
	if d.Decode(&offer) != nil || d.Decode(new(any)) != io.EOF || offer.Shadow && offer.Readback != nil ||
		!offer.Shadow && !captureconfig.DefaultOn(os.Getenv("SYNC_PART_CUSTODY")) {
		w.WriteHeader(http.StatusConflict)
		return
	}
	cuts, err := s.store.OfferRecording(r.Context(), uid, offer, sessionprivacy.CheckRecordingParts)
	if offer.Shadow {
		answerRecordingShadow(w, cuts, err)
		return
	}
	states, ok := sessionstore.RecordingDispositions(cuts, offer.Readback)
	if err != nil || !ok {
		w.WriteHeader(http.StatusConflict)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "cuts": cuts, "parts": states, "transcribe": captureconfig.DefaultOn(os.Getenv("SYNC_PART_TRANSCRIBE"))})
}

// answerRecordingShadow names the refusal, which a real offer never does. It reads the same fences and writes nothing.
func answerRecordingShadow(w http.ResponseWriter, cuts []rules.RecordingCut, err error) {
	reply := map[string]any{"version": 1, "cuts": cuts}
	switch {
	case errors.Is(err, sessionstore.ErrRecordingBounds):
		reply = map[string]any{"version": 1, "refused": "bounds"}
	case errors.Is(err, sessionprivacy.ErrRecordingFenced):
		reply = map[string]any{"version": 1, "refused": "privacy"}
	case err != nil:
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, reply)
}
