package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Correlate the attempts of one piece without exposing its storage key or an owner identifier.
func noWordsLogger(logger *slog.Logger, secret []byte, clk clock.Clock) func(session.Chunk, bool) {
	if logger == nil || len(secret) == 0 {
		return nil
	}
	return func(c session.Chunk, retried bool) {
		if c.Key == "" || (c.Route != session.Soniox && c.Route != session.Modulate) {
			return
		}
		mac := hmac.New(sha256.New, secret)
		day := clk.Now().UTC().Format(time.DateOnly)
		mac.Write([]byte("no-words-piece:" + day + ":" + string(c.Key)))
		seconds := c.CaptureEnd - c.CaptureStart
		var meta session.Metadata
		order := "unknown"
		var heard, speech any
		if json.Unmarshal(c.Metadata, &meta) == nil {
			order = vendorOrder(c.Route, meta)
			// Some GPU handovers cover the entire piece after a lost lease. That is no VAD verdict.
			if n, err := session.SpeechLength(meta.VendorSpans, seconds); err == nil && n > 0 && meta.GPUHandover == nil {
				heard, speech = true, n
			}
		}
		outcome := "failed"
		if retried {
			outcome = "retried"
		}
		logger.Info("go_batch_no_words", "piece_id", hex.EncodeToString(mac.Sum(nil)[:12]), "source_seconds", seconds,
			"route", string(c.Route), "vendor_order", order, "outcome", outcome, "heard", heard, "speech_seconds", speech)
	}
}

// Report the routing sequence through this attempt. Recovery may have lost earlier history.
func vendorOrder(route session.Route, meta session.Metadata) string {
	if meta.VendorResend == session.ResendRecovered || meta.VendorResend == session.ResendFinal {
		return "unknown"
	}
	if meta.VendorResend == "" && (meta.GPUHandover == nil || route != session.Soniox) {
		return string(route)
	}
	if route == session.Soniox {
		return "modulate,soniox"
	}
	return "soniox,modulate"
}
