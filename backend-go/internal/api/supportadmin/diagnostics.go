package supportadmin

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (s service) diagnostics(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	bundle, err := s.ports.Diagnostics.Bundle(ctx, call, req.target, req.attributes.TicketID)
	if err != nil {
		return apix.Output{}, readError(err, "Ticket not found")
	}
	// The bundle object itself is the Python response contract.
	return output(map[string]any{"bundle": bundle})
}

func (s service) chunkLookup(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	page, err := s.ports.Chunks.ChunkPage(ctx, call, req.target, req.chunk, s.ports.Clock.Now())
	if err != nil {
		return apix.Output{}, unavailable("Recording diagnostics unavailable")
	}
	var report map[string]any
	if page.Report != nil {
		report, err = s.projectChunks(ctx, call, req.target, page.Report)
		if err != nil {
			return apix.Output{}, unavailable("Recording diagnostics unavailable")
		}
	}
	return output(map[string]any{"report": report, "next": page.Next})
}

func (s service) projectChunks(ctx context.Context, call apix.Call, uid TargetUID, raw map[string]any) (map[string]any, error) {
	rows := list(raw["chunks"])
	handles := make([]string, 0, len(rows))
	for _, row := range rows {
		if receipt, ok := row["receipt"].(string); ok && receipt != "" {
			handles = append(handles, receipt)
		}
	}
	slices.Sort(handles)
	evidence, err := s.chunkEvidence(ctx, call, uid, slices.Compact(handles))
	if err != nil {
		return nil, err
	}
	chunks := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		chunk := fields(row, "key", "start_ms", "end_ms", "estimated", "state", "sealed_ms", "phone_accepted_ms", "phone_confirmed_ms")
		chunk["server"] = nil
		if receipt, present := row["receipt"].(string); present {
			if milestones, ok := evidence[receipt]; ok {
				chunk["server"] = milestones
			}
		}
		chunks = append(chunks, chunk)
	}
	report := fields(raw, "version", "window", "observed_ms", "since_ms", "platform", "build", "firmware", "report_id", "page", "pages", "omitted")
	report["chunks"] = chunks
	if health, ok := raw["health"].(map[string]any); ok {
		report["health"] = fields(health, "reconnects", "failed_connects", "battery_min", "battery_max",
			"packets_received", "packets_expected", "pending_audio_ms", "weakest_disconnect_rssi")
	}
	if storage, ok := raw["phone_storage"].(map[string]any); ok {
		report["phone_storage"] = fields(storage, "observed_ms", "audio_bytes", "database_bytes", "model_bytes", "cache_bytes", "other_bytes")
	}
	if values, ok := raw["phone_intervals"]; ok {
		intervals := make([]map[string]any, 0)
		for _, row := range list(values) {
			intervals = append(intervals, fields(row, "interval_id", "start_ms", "end_ms", "mode", "network", "app_state", "cpu_ms",
				"rss_start_bytes", "rss_end_bytes", "unplugged_endpoint_drop_pp", "thermal_elevated", "wal_written_bytes",
				"batch_body_attempted_bytes", "ble_bytes", "websocket_bytes"))
		}
		report["phone_intervals"] = intervals
	}
	return report, nil
}

func (s service) chunkEvidence(ctx context.Context, call apix.Call, uid TargetUID, receipts []string) (map[string]SyncEvidence, error) {
	receipts = slices.DeleteFunc(receipts, func(receipt string) bool { return !validReceipt(receipt) })
	if len(receipts) == 0 {
		return map[string]SyncEvidence{}, nil
	}
	return s.ports.Ledger.Evidence(ctx, call, uid, receipts)
}

func validReceipt(value string) bool {
	if rest, ok := strings.CutPrefix(value, "bp_"); ok {
		if digest(strings.TrimPrefix(rest, "wh_")) {
			return true
		}
		value = rest
	}
	if len(value) != 36 {
		return false
	}
	parts := strings.Split(value, "-")
	if len(parts) != 5 {
		return false
	}
	for i, n := range []int{8, 4, 4, 4, 12} {
		if len(parts[i]) != n || !allIn(parts[i], "0123456789abcdef") {
			return false
		}
	}
	return true
}
