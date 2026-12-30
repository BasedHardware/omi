package main

import (
	"encoding/json"
	"io"
	"net/http"
	"os"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

func (s sessionHTTP) recordingOffer(w http.ResponseWriter, r *http.Request, uid string) {
	var offer sessionstore.RecordingOffer
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 6<<20))
	d.DisallowUnknownFields()
	if !captureconfig.DefaultOn(os.Getenv("SYNC_PART_CUSTODY")) || d.Decode(&offer) != nil || d.Decode(new(any)) != io.EOF {
		w.WriteHeader(http.StatusConflict)
		return
	}
	cuts, err := s.store.OfferRecording(r.Context(), uid, offer, sessionprivacy.CheckRecordingParts)
	states, ok := sessionstore.RecordingDispositions(cuts, offer.Readback)
	if err != nil || !ok {
		w.WriteHeader(http.StatusConflict)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "cuts": cuts, "parts": states, "transcribe": captureconfig.DefaultOn(os.Getenv("SYNC_PART_TRANSCRIBE"))})
}
