package adminopstail

import (
	"context"
	"maps"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) uploadListing(ctx context.Context, c apix.Call, uid string, record *Outcome) (Object, error) {
	rows, err := p.Customer.HeldUploads(ctx, c, uid, p.Config.Stage)
	if err != nil {
		record.ErrorType = "InvalidSyncStage"
		return nil, err
	}
	uploads := []Object{}
	var total int64
	for _, row := range rows[:min(200, len(rows))] {
		id := text(row["job_id"])
		if row["dispatch_protocol"] != "stt_cap_hold_v1" || id == "" || utf8.RuneCountInString(id) > 128 || strings.Contains(id, "/") || strings.HasPrefix(id, "bp_") {
			continue
		}
		ids := make(map[string]bool)
		for _, v := range array(row["cap_hold_ids"]) {
			if name := text(v); name != "" {
				ids[name] = true
			}
		}
		holds, readErr := p.Customer.CapHolds(ctx, c, uid, slices.Sorted(maps.Keys(ids)))
		if readErr != nil {
			return nil, readErr
		}
		seconds, calcErr := heldSeconds(holds)
		if calcErr != nil {
			record.ErrorType = "ValueError"
			return nil, calcErr
		}
		total += seconds
		uploads = append(uploads, Object{"job_id": id, "holds": len(ids), "holds_present": len(holds), "held_seconds": seconds, "created_at": actionFields(row, "created_at")["created_at"]})
	}
	slices.SortStableFunc(uploads, func(a, b Object) int { return strings.Compare(text(a["job_id"]), text(b["job_id"])) })
	record.Summary = Object{"uploads": len(uploads), "held_seconds": total, "truncated": len(rows) > 200}
	return Object{"uid": uid, "uploads": uploads, "count": len(uploads), "held_seconds": total, "truncated": len(rows) > 200}, nil
}

func heldSeconds(holds []Object) (int64, error) {
	var total float64
	for _, hold := range holds {
		if hold["state"] != "held" && hold["failed_reconciliation"] != true {
			continue
		}
		if hold["piece_plan"] == nil {
			n, err := seconds(hold["seconds"])
			if err != nil {
				return 0, err
			}
			total += n
			continue
		}
		receipts := object(hold["piece_receipts"])
		processed := array(hold["processed_paths"])
		for path, piece := range object(hold["piece_plan"]) {
			if slices.Contains(processed, any(path)) || object(receipts[path])["state"] == "transcribed" {
				continue
			}
			n, err := seconds(object(piece)["seconds"])
			if err != nil {
				return 0, err
			}
			total += n
		}
	}
	return int64(total), nil
}

func seconds(v any) (float64, error) {
	switch n := v.(type) {
	case int64:
		return max(0, float64(n)), nil
	case float64:
		return max(0, n), nil
	case string:
		if n != "" {
			f, err := strconv.ParseFloat(n, 64)
			return max(0, f), err
		}
	}
	return 0, nil
}
