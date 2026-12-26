package main

import (
	"cmp"
	"context"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func (p *mcpReads) otherRead(ctx context.Context, c apix.Call, tool string, q mcpoauth.ReadQuery) (mcpRow, error) {
	switch tool {
	case "get_user_profile":
		return p.profile(ctx, c)
	case "search_action_items":
		return p.findTasks(ctx, c, q)
	case "get_daily_summaries":
		return p.recapPage(ctx, c, q)
	}
	uid := c.Tenant()
	var out mcpRow
	err := p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		switch tool {
		case "get_goals":
			rows, err := goalstore.MCPGoals(tx, q.IncludeInactive)
			out = mcpRow{"goals": rows}
			return err
		case "get_people":
			out, e = peopleRows(tx)
		case "get_x_posts", "search_x_posts":
			out, e = postRows(tx, q)
		case "get_deleted_conversations":
			out, e = deletionPage(tx, uid, q)
		case "get_screen_activity":
			out, e = screenPage(tx, uid, q)
		default:
			return mcpoauth.ReadError(400, "Unknown tool")
		}
		return e
	})
	return out, err
}

func (p *mcpReads) profile(ctx context.Context, c apix.Call) (mcpRow, error) {
	var r mcpRow
	err := p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var root struct {
			Profile map[string]any `firestore:"ai_user_profile"`
		}
		if _, readErr := tx.Get(nil, &root); readErr != nil {
			return readErr
		}
		var checkErr error
		r, checkErr = tx.CurrentProfile(root.Profile)
		return checkErr
	})
	if err != nil {
		return nil, err
	}
	if !visibleMCPRow(r) || mcpString(r, "profile_text") == "" {
		return mcpRow{"profile": nil, "message": "No profile has been generated for this user yet."}, nil
	}
	ids := []any{}
	if raw, ok := r["source_memory_ids"].([]any); ok && raw != nil {
		ids = raw
	}
	return mcpRow{"profile_text": r["profile_text"], "generated_at": r["generated_at"], "data_sources_used": r["data_sources_used"], "source_memory_ids": ids}, nil
}

const mcpVisibility = " hidden suppressed is_locked deleted pre_pairing_quarantined home_hidden_reason"

func visibleMCPRow(row mcpRow) bool {
	return playback.Active(row) && (row["hidden"] == nil || row["hidden"] == false) && (row["suppressed"] == nil || row["suppressed"] == false)
}

func peopleRows(tx docstore.TenantReadTx) (mcpRow, error) {
	docs, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "people", Fields: strings.Fields("name created_at is_dismissed speech_sample_transcripts" + mcpVisibility), Limit: 501})
	if err != nil {
		return nil, err
	}
	if len(docs) > 500 {
		return nil, mcpoauth.ReadError(503, "People list exceeds the read budget")
	}
	people := []mcpRow{}
	for _, doc := range docs {
		r := doc.Fields
		if !visibleMCPRow(r) || r["is_dismissed"] == true {
			continue
		}
		samples, ok := r["speech_sample_transcripts"].([]any)
		if !ok {
			samples = nil
		}
		transcripts := []string{}
		for _, s := range samples[:min(5, len(samples))] {
			if text, ok := s.(string); ok {
				transcripts = append(transcripts, text)
			}
		}
		people = append(people, mcpRow{"id": path.Base(doc.Path), "name": mcpString(r, "name"), "created_at": r["created_at"], "speech_sample_transcripts": transcripts})
	}
	return mcpRow{"people": people}, nil
}

func postRows(tx docstore.TenantReadTx, q mcpoauth.ReadQuery) (mcpRow, error) {
	scan := docstore.GroupScan{Collection: "x_posts", Fields: strings.Fields("text kind created_at" + mcpVisibility), Limit: q.Limit}
	if q.Kind != "" {
		scan.Filters = []docstore.Filter{{Field: "kind", Operator: "==", Value: q.Kind}}
		scan.Limit = 501
	} else {
		scan.Orders = []docstore.ScanOrder{{Field: "created_at", Descending: true}}
		scan.DocumentIDDescending = true
		if q.Query != "" {
			scan.Limit = 200
		}
	}
	docs, err := tx.ScanChildren(nil, scan)
	if err != nil {
		return nil, err
	}
	if len(docs) > 500 {
		return nil, mcpoauth.ReadError(503, "Post list exceeds the read budget")
	}
	if q.Kind != "" {
		slices.SortStableFunc(docs, func(a, b docstore.ScanRow) int {
			return cmp.Compare(postDate(b.Fields), postDate(a.Fields))
		})
	}
	loc, err := time.LoadLocation(q.Zone)
	if err != nil {
		return nil, err
	}
	posts := []mcpRow{}
	for _, doc := range docs {
		r := doc.Fields
		if !visibleMCPRow(r) {
			continue
		}
		created := r["created_at"]
		if stamp, ok := created.(time.Time); ok {
			created = stamp.In(loc)
		}
		posts = append(posts, mcpRow{"id": path.Base(doc.Path), "text": r["text"], "kind": r["kind"], "created_at": created})
	}
	if q.Query != "" {
		posts = overlap(q, posts, "text")
	}
	return mcpRow{"posts": posts[:min(len(posts), q.Limit)]}, nil
}

func postDate(row mcpRow) string {
	if t, ok := row["created_at"].(time.Time); ok {
		return t.UTC().Format(time.RFC3339Nano)
	}
	return mcpString(row, "created_at")
}

func deletionPage(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery) (mcpRow, error) {
	const tool = "get_deleted_conversations"
	filters := mcpRow{"deleted_since": mcpoauth.ISOStamp(q.Since)}
	lower := time.Unix(0, 0).UTC()
	if q.Since != nil {
		lower = *q.Since
	}
	scan := docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"deleted_at"}, Limit: q.Limit + 1, Orders: []docstore.ScanOrder{{Field: "deleted_at"}}, Filters: []docstore.Filter{{Field: "deleted_at", Operator: ">=", Value: lower}}}
	if q.Cursor != "" {
		pos, err := mcpoauth.Position(q.Cursor, uid, tool, filters)
		if err != nil {
			return nil, err
		}
		id := mcpString(pos, "id")
		stamp, err := time.Parse(time.RFC3339Nano, mcpString(pos, "ts"))
		if err != nil || !mcpoauth.ValidID(id) {
			return nil, mcpoauth.ReadError(400, "Invalid cursor")
		}
		scan.AfterPath = "users/" + uid + "/deleted_conversations/" + id
		scan.After = []any{stamp}
	}
	docs, err := tx.ScanChildren(nil, scan)
	if err != nil {
		return nil, err
	}
	rows := []mcpRow{}
	for _, doc := range docs {
		rows = append(rows, mcpRow{"id": path.Base(doc.Path), "deleted_at": doc.Fields["deleted_at"]})
	}
	n, err := admittedRows(rows, q.Limit)
	if err != nil {
		return nil, err
	}
	out := mcpRow{"deleted": rows[:n], "has_more": n < len(rows), "next_cursor": nil}
	if n < len(rows) {
		last := rows[n-1]
		out["next_cursor"] = mcpoauth.ListCursor(uid, tool, filters, mcpRow{"ts": last["deleted_at"], "id": last["id"]})
	}
	return out, nil
}
