package adminopstailstore

import (
	"bytes"
	"compress/zlib"
	"context"
	"encoding/json"
	"errors"
	"io"
	"path"
	"time"

	firestoreadmin "google.golang.org/api/firestore/v1"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type object = map[string]any

// Retention reports document shape and storage metadata without fetching audio.
type Retention struct {
	DB                                               *docstore.Store
	Objects                                          *storage.Service
	Backups                                          *firestoreadmin.Service
	Database, Archive, Regional, Derived, Recordings string
}

// Check counts retained objects and audit costs for one conversation or UTC month.
func (r Retention) Check(ctx context.Context, c apix.Call, uid, cid, month string, record *adminopstail.Outcome) (map[string]any, error) {
	if c.Principal().Class != apix.AuthSupportCaller || r.Objects == nil {
		return nil, errors.New("retention unavailable")
	}
	rows, err := r.selectConversations(ctx, c, uid, cid, month)
	if err != nil {
		record.ErrorType = "ValueError"
		return nil, err
	}
	capped := len(rows) > 200
	reads := max(1, len(rows)) + 3
	if capped {
		rows = rows[:200]
	}
	var listing, objects, withAudio int
	for _, row := range rows {
		id, ok := row["id"].(string)
		if !ok {
			return nil, docstore.ErrPath
		}
		reports, count, listErr := r.listAudio(ctx, uid, id)
		if listErr != nil {
			record.ErrorType = cloudError(listErr)
			return nil, listErr
		}
		listing += len(reports) * 2
		row["storage"] = reports
		objects += count
		if count != 0 {
			withAudio++
		}
	}
	account, err := r.account(ctx, c, uid)
	if err != nil {
		return nil, err
	}
	record.Summary = object{"conversations_checked": len(rows), "conversations_with_audio": withAudio, "objects_total": objects, "listing_calls": listing, "firestore_reads": reads, "capped": capped}
	return object{"account": account, "conversations": rows, "capped": capped, "conversation_cap": 200, "backups": r.backups(ctx), "counters": object{"listing_calls": listing, "firestore_reads": reads}, "listing_calls": listing, "firestore_reads": reads}, nil
}

func (r Retention) selectConversations(ctx context.Context, c apix.Call, uid, cid, month string) ([]object, error) {
	fields := []string{"created_at", "started_at", "finished_at", "status", "discarded", "structured.title", "data_protection_level", "transcript_segments", "transcript_segments_compressed"}
	var rows []object
	err := r.DB.ReadTenant(ctx, target{uid, c}, func(tx docstore.TenantReadTx) error {
		if cid != "" {
			snaps, err := tx.GetMasked("conversations", []string{cid}, fields)
			if err != nil {
				return err
			}
			rows = []object{conversationShape(cid, snaps[0].Fields, snaps[0].Exists)}
			return nil
		}
		start, err := time.Parse("2006-1", month)
		if err != nil {
			return err
		}
		page, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "conversations", Fields: fields, Limit: 201, Orders: []docstore.ScanOrder{{Field: "created_at"}}, Filters: []docstore.Filter{{Field: "created_at", Operator: ">=", Value: start}, {Field: "created_at", Operator: "<", Value: start.AddDate(0, 1, 0)}}})
		if err != nil {
			return err
		}
		rows = make([]object, 0, len(page))
		for _, item := range page {
			rows = append(rows, conversationShape(path.Base(item.Path), item.Fields, true))
		}
		return nil
	})
	return rows, err
}

func conversationShape(id string, d object, found bool) object {
	row := object{"id": id, "exists": found}
	if !found {
		return row
	}
	for _, key := range []string{"created_at", "started_at", "finished_at", "discarded", "data_protection_level"} {
		row[key] = retentionStamp(d[key])
	}
	row["conversation_status"] = d["status"]
	structured, ok := d["structured"].(object)
	if ok {
		row["title"] = structured["title"]
	} else {
		row["title"] = nil
	}
	row["transcript_present"], row["segment_count"] = segmentShape(d)
	return row
}

func segmentShape(d object) (bool, any) {
	v := d["transcript_segments"]
	switch x := v.(type) {
	case nil:
		return false, nil
	case []any:
		if len(x) == 0 {
			return false, 0
		}
	case []byte:
		if len(x) == 0 {
			return false, 0
		}
	case object:
		if len(x) == 0 {
			return false, 0
		}
	case string:
		if x == "" {
			return false, 0
		}
	case bool:
		if !x {
			return false, 0
		}
	case int64:
		if x == 0 {
			return false, 0
		}
	}
	if d["data_protection_level"] == "enhanced" {
		return true, "encrypted"
	}
	switch x := v.(type) {
	case []any:
		return true, len(x)
	case string:
		return true, "encrypted"
	case []byte:
		if d["transcript_segments_compressed"] == true {
			return true, compressedCount(x)
		}
	}
	return true, nil
}

func compressedCount(data []byte) (result any) {
	reader, err := zlib.NewReader(bytes.NewReader(data))
	if err != nil {
		return nil
	}
	defer func() {
		if closeErr := reader.Close(); closeErr != nil {
			result = nil
		}
	}()
	decoder := json.NewDecoder(io.LimitReader(reader, 64<<20))
	first, err := decoder.Token()
	if err != nil || first != json.Delim('[') {
		return nil
	}
	n := 0
	for decoder.More() {
		var entry json.RawMessage
		if decoder.Decode(&entry) != nil {
			return nil
		}
		n++
	}
	if _, err = decoder.Token(); err != nil {
		return nil
	}
	if _, err = decoder.Token(); !errors.Is(err, io.EOF) {
		return nil
	}
	return n
}

func retentionStamp(v any) any {
	t, ok := v.(time.Time)
	if !ok {
		return v
	}
	if t.Nanosecond() != 0 {
		return t.UTC().Format("2006-01-02 15:04:05.000000+00:00")
	}
	return t.UTC().Format("2006-01-02 15:04:05+00:00")
}

func (r Retention) account(ctx context.Context, c apix.Call, uid string) (object, error) {
	result := object{}
	err := r.DB.FencedRead(ctx, target{uid, c}, uid, func(tx *docstore.Tx) error {
		for _, root := range []string{"legal_holds", "legal_hold_deletion_gates", "account_deletions"} {
			ref, err := docstore.Doc(root, uid)
			if err != nil {
				return err
			}
			var data object
			found, err := tx.Get(ref, &data)
			if err != nil {
				return err
			}
			accountField(result, root, data, found)
		}
		return nil
	})
	return result, err
}

func accountField(out object, root string, data object, found bool) {
	switch root {
	case "account_deletions":
		out["account_deletion_marker"] = found
	case "legal_holds":
		out["legal_hold"] = nil
		if found {
			hold := object{"active": nil, "issuer": nil}
			for k, v := range data {
				hold[k] = retentionStamp(v)
			}
			out["legal_hold"] = hold
		}
	case "legal_hold_deletion_gates":
		out["deletion_gate"] = nil
		if found {
			out["deletion_gate"] = object{"kind": data["kind"], "state": data["state"], "started_at": retentionStamp(data["started_at"]), "finished_at": retentionStamp(data["finished_at"])}
		}
	}
}
