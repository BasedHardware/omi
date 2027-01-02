package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

type oweOptions struct {
	apply              bool
	batch, max         int
	pause, window      time.Duration
	before, undo, from time.Time
}

func oweFlags(args []string) (oweOptions, error) {
	var o oweOptions
	f := flag.NewFlagSet("owe-audio", flag.ContinueOnError)
	f.SetOutput(io.Discard)
	f.BoolVar(&o.apply, "apply", false, "")
	f.IntVar(&o.batch, "batch", 200, "")
	f.IntVar(&o.max, "max", 0, "")
	f.DurationVar(&o.pause, "pause", 0, "")
	f.DurationVar(&o.window, "window", time.Minute, "")
	invalid := errors.New("invalid owe-audio arguments")
	for name, dst := range map[string]*time.Time{"from": &o.from, "expires-before": &o.before, "undo": &o.undo} {
		f.Func(name, "", func(raw string) error {
			t, err := time.Parse(time.RFC3339Nano, raw)
			if err != nil || t.IsZero() || t.Nanosecond()%1000 != 0 {
				return invalid
			}
			*dst = t
			return nil
		})
	}
	if f.Parse(args) != nil || f.NArg() != 0 || o.batch < 1 || o.batch > 200 || o.max < 0 || o.pause < 0 ||
		o.window < time.Microsecond || o.window%time.Microsecond != 0 ||
		!o.undo.IsZero() && (o.apply || !o.before.IsZero() || !o.from.IsZero()) {
		return o, invalid
	}
	return o, nil
}

func runOweAudio(ctx context.Context, args []string, lookup lookupEnv, out io.Writer) error {
	o, err := oweFlags(args)
	if err != nil {
		return err
	}
	if mode, _ := lookup("GO_BATCH_SAVE_SESSION_AUDIO"); mode != "off" && mode != "pull" {
		return errors.New("owe-audio requires off or pull")
	}
	raw, _ := lookup("DATABASE_URL")
	if !validDatabaseURL(raw) {
		return errors.New("invalid audio database configuration")
	}
	cfg, err := pgxpool.ParseConfig(raw)
	if err != nil {
		return errors.New("invalid audio database configuration")
	}
	cfg.ConnConfig.ConnectTimeout = 5 * time.Second
	params := cfg.ConnConfig.RuntimeParams
	params["statement_timeout"] = "5s"
	params["lock_timeout"] = "2s"
	params["plan_cache_mode"] = "force_generic_plan"
	params["enable_seqscan"] = "off"
	params["enable_bitmapscan"] = "off"
	params["default_transaction_isolation"] = "read committed"
	if !o.apply && o.undo.IsZero() {
		params["default_transaction_read_only"] = "on"
	}
	conn, err := pgx.ConnectConfig(ctx, cfg.ConnConfig)
	if err != nil {
		return errors.New("audio database unavailable")
	}
	repair := &sessionstore.AudioRepair{Conn: conn}
	err = o.run(ctx, repair, json.NewEncoder(out))
	closeConn(ctx, conn)
	// Neither flag errors nor PostgreSQL diagnostics may disclose parameters.
	if err != nil {
		if ctx.Err() != nil {
			return errors.New("audio inventory interrupted")
		}
		return errors.New("owe-audio stopped, check plans, checkpoint and database limits")
	}
	return nil
}

func (o oweOptions) run(ctx context.Context, a *sessionstore.AudioRepair, out *json.Encoder) error {
	start := time.Now()
	undo := !o.undo.IsZero()
	stamp := o.undo
	if o.apply {
		stamp = start.UTC().Truncate(time.Microsecond)
	}
	if undo || o.apply {
		if err := out.Encode(map[string]time.Time{"run_stamp": stamp}); err != nil {
			return err
		}
	}
	if !o.from.IsZero() {
		if err := out.Encode(map[string]string{"warning": "sessions and people may be counted twice across parts"}); err != nil {
			return err
		}
	}
	if err := a.CheckPlans(ctx, o.apply, undo, func(p sessionstore.AudioPlanCheck) error { return out.Encode(p) }); err != nil {
		return err
	}
	return o.walk(ctx, a, out, start, stamp)
}

func (o oweOptions) walk(ctx context.Context, a *sessionstore.AudioRepair, out *json.Encoder, start, stamp time.Time) error {
	now := start.UTC().Truncate(time.Microsecond)
	undo := !o.undo.IsZero()
	if !undo {
		a.Start(now, o.from)
	}
	r := &a.Report
	tick := time.NewTicker(time.Minute)
	defer tick.Stop()
	for undo || r.Next.Before(now) {
		done, err := o.step(ctx, a, out, now, stamp)
		if err != nil || done && undo {
			return err
		}
		if done || !r.Next.Before(now) {
			break
		}
		if err = o.wait(ctx, tick.C, start, r, out); err != nil {
			return err
		}
	}
	return out.Encode(r)
}

func (o oweOptions) wait(ctx context.Context, tick <-chan time.Time, start time.Time, r *sessionstore.AudioReport, out *json.Encoder) error {
	resume := time.After(o.pause)
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-resume:
			return ctx.Err()
		case <-tick:
			if err := out.Encode(map[string]any{"elapsed_seconds": int(time.Since(start).Seconds()), "progress": r}); err != nil {
				return err
			}
		}
	}
}

// Read the next window only after the last one commits. One step includes
// at most one batch, even when more candidates share its timestamp.
func (o oweOptions) step(ctx context.Context, a *sessionstore.AudioRepair, out *json.Encoder, now, stamp time.Time) (bool, error) {
	if o.undo.IsZero() && a.Remaining() == 0 {
		if err := a.Read(ctx, now, o.before, o.window, o.apply); err != nil || a.Remaining() == 0 {
			return false, err
		}
	}
	r := &a.Report
	n := o.batch
	if o.max > 0 {
		n = min(n, o.max-r.Changed)
	}
	var changed int
	var err error
	if o.apply {
		changed, err = a.Mark(ctx, n, stamp, time.Now())
	} else {
		changed, err = a.Undo(ctx, n, stamp)
	}
	if err != nil {
		return false, err
	}
	r.Changed += changed
	done := !o.apply && changed < n || o.max > 0 && r.Changed == o.max
	return done, out.Encode(map[string]int64{"changed": int64(r.Changed), "rows_read": r.Rows})
}
