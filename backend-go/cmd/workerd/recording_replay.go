package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
)

// Supply the owner and span on stdin so neither appears in process listings.
// Backend errors can contain identifiers. Return only closed diagnostics.
func recordingReplay(ctx context.Context, lookup lookupEnv, in io.Reader, out io.Writer) error {
	var key struct {
		Owner string `json:"owner"`
		Span  string `json:"span"`
	}
	if json.NewDecoder(io.LimitReader(in, 8192)).Decode(&key) != nil || key.Owner == "" || key.Span == "" {
		return errors.New("expected owner and span JSON on stdin")
	}
	raw, _ := lookup("DATABASE_URL")
	project, _ := lookup("FIRESTORE_PROJECT")
	database, err := readFirestoreDatabase(lookup, project)
	if err != nil || project == "" || !validDatabaseURL(raw) {
		return errors.New("invalid replay configuration")
	}
	cfg, err := pgx.ParseConfig(raw)
	if err != nil {
		return errors.New("invalid replay database")
	}
	cfg.RuntimeParams["default_transaction_read_only"] = "on"
	cfg.RuntimeParams["statement_timeout"] = "5s"
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	conn, err := pgx.ConnectConfig(ctx, cfg)
	if err != nil {
		return errors.New("replay database unavailable")
	}
	defer closeConn(ctx, conn)
	var r rules.Row
	if err = conn.QueryRow(ctx, "SELECT state,conversation_id,words_rev,shown_rev FROM recordings WHERE uid=$1 AND span_id=$2", key.Owner, key.Span).Scan(&r.State, &r.Conversation, &r.WordsRev, &r.ShownRev); err != nil || !r.State.Valid() {
		return errors.New("recording unavailable")
	}
	reader, err := docstore.Open(ctx, docstore.Config{Project: project, Database: database})
	if err != nil {
		return errors.New("replay reader unavailable")
	}
	var row map[string]any
	err = reader.ReadTenant(ctx, replayOwner(key.Owner), func(tx docstore.TenantReadTx) error {
		found, e := tx.Get([]string{"conversations", r.Conversation}, &row)
		if e != nil || !found {
			return errors.New("conversation unavailable")
		}
		return nil
	})
	if closeErr := reader.Close(); err != nil || closeErr != nil {
		return errors.New("conversation unavailable")
	}
	return compareHome(r, row, lookup, out)
}

type replayOwner string

func (o replayOwner) Tenant() string { return string(o) }
func (replayOwner) Err() error       { return nil }

func compareHome(r rules.Row, row map[string]any, lookup lookupEnv, out io.Writer) error {
	config := readmodel.HomeConfig{}
	for _, k := range homeproject.ConfigKeys() {
		if v, set := lookup(k); set {
			config[k] = v
		}
	}
	served, err := homeproject.ListRow(row, readmodel.ListRowInputs{Config: config, Now: time.Now()})
	if err != nil {
		return errors.New("home projection unavailable")
	}
	step, ok := served["home_step"].(string)
	if !ok && served["home_step"] != nil {
		return errors.New("invalid home step")
	}
	switch step {
	case "", "ready", "noise", "transcribing", "writing_notes", "failed":
	default:
		return errors.New("unknown home step")
	}
	expected := rules.HomeStep(r)
	return json.NewEncoder(out).Encode(map[string]any{"state": r.State, "expected": expected, "home_step": step, "match": expected == step, "revision_shown": r.WordsRev > 0 && r.WordsRev == r.ShownRev})
}
