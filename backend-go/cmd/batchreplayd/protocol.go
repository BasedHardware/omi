package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"os"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
)

type protocol struct {
	mu            sync.Mutex
	fixtures, sha string
	replay        *replayDatabase
	meter         *statementMeter
	session       *sessionReplay
	quiet         []byte
	initialized   bool
	index         int
	last          *checkpoint
	failed        bool
}

type checkpoint struct {
	Step       int    `json:"step"`
	Records    int    `json:"records"`
	Committed  int    `json:"committed_units"`
	Statements *int64 `json:"postgres_statements"`
	InputUnits int    `json:"input_units,omitempty"`
}

type stepRequest struct {
	Step struct {
		batchstub.Step
		Case  *batchstub.Case `json:"case"`
		Final bool            `json:"final"`
	} `json:"step"`
}

func (p *protocol) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /replay/v1/step", p.step)
	mux.HandleFunc("GET /replay/v1/checkpoint", p.checkpoint)
	mux.HandleFunc("GET /replay/v1/final", p.final)
	return mux
}

// Wait for in-flight mutations before closing the replay stores.
func (p *protocol) result() error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.failed || p.initialized && p.quiet == nil {
		return errors.New("replay did not finish")
	}
	return nil
}

func (p *protocol) step(w http.ResponseWriter, req *http.Request) {
	ctx, cancel := context.WithTimeout(req.Context(), 28*time.Second)
	defer cancel()
	var input stepRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, req.Body, 4<<20))
	if err := decoder.Decode(&input); err != nil || decoder.Decode(new(json.RawMessage)) != io.EOF {
		http.Error(w, "invalid replay request", http.StatusBadRequest)
		return
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.failed || ctx.Err() != nil {
		http.Error(w, "replay unavailable", http.StatusBadRequest)
		return
	}
	err := p.apply(ctx, input)
	if err != nil {
		p.failed = true
		slog.Error("replay step failed", "index", p.index, "action", input.Step.Do)
		http.Error(w, "replay step failed", http.StatusUnprocessableEntity)
		return
	}
	write(w, "application/json", []byte("{}\n"))
}

func (p *protocol) apply(ctx context.Context, input stepRequest) error {
	if input.Step.Do == "init" {
		if p.initialized || p.replay == nil || input.Step.Case == nil || !input.Step.Final {
			return errors.New("expected one case")
		}
		c := input.Step.Case
		timeline, err := loadFixture(p.fixtures, c.Timeline())
		if err != nil {
			return err
		}
		corpus, err := batchstub.OpenSessionCorpus(*c, timeline, p.sha)
		if err == nil {
			p.session, err = openSessionReplay(ctx, p.replay, corpus, c.Name, p.sha)
			if err == nil && p.meter != nil {
				var count int64
				count, err = p.meter.count(ctx)
				if err == nil {
					p.meter.before += count
				}
			}
		}
		p.initialized = err == nil
		return err
	}
	if !p.initialized || input.Step.Case != nil || input.Step.Final || p.quiet != nil {
		return errors.New("expected case initialization")
	}
	return p.sessionStep(ctx, input.Step.Step)
}

func (p *protocol) checkpoint(w http.ResponseWriter, _ *http.Request) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.last == nil || p.failed {
		http.Error(w, "checkpoint unavailable", http.StatusConflict)
		return
	}
	data, err := json.Marshal(p.last)
	if err != nil {
		http.Error(w, "checkpoint unavailable", http.StatusInternalServerError)
		return
	}
	write(w, "application/json", data)
}

func write(w http.ResponseWriter, media string, data []byte) {
	w.Header().Set("Content-Type", media)
	if _, err := w.Write(data); err != nil {
		slog.Error("could not write replay response")
	}
}

func readFixture(file *os.File, limit int64) (data []byte, err error) {
	defer func() { err = errors.Join(err, file.Close()) }()
	info, err := file.Stat()
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() > limit {
		return nil, errors.New("invalid fixture size or type")
	}
	data = make([]byte, info.Size())
	if _, err = io.ReadFull(file, data); err != nil {
		return nil, err
	}
	if _, err = file.Read(make([]byte, 1)); !errors.Is(err, io.EOF) {
		return nil, errors.New("fixture changed while reading")
	}
	return data, nil
}

func loadFixture(dir, key string) (data []byte, err error) {
	var expected string
	switch key {
	case "public-libri-v1":
		expected = "fa9c89837c30ce7e0852427342c86aac2503ae8debc1fde0ea25e85b7772a521"
	case "silence-v1":
		expected = "641c8187b2aa1c1c28e113f382be5787e8a8e1ac5bec0dd8cf14314fd0954786"
	default:
		return nil, errors.New("unknown fixture")
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, root.Close()) }()
	file, err := root.Open(key + ".json")
	if err != nil {
		return nil, err
	}
	data, err = readFixture(file, 64<<10)
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(data)
	if hex.EncodeToString(sum[:]) != expected {
		return nil, errors.New("fixture digest mismatch")
	}
	return data, nil
}

func (p *protocol) sessionStep(ctx context.Context, step batchstub.Step) error {
	if step.Do != "finish" {
		if err := p.session.step(ctx, step); err != nil {
			return err
		}
		p.index++
		return nil
	}
	if err := p.session.finish(ctx); err != nil {
		return err
	}
	var statements *int64
	if p.meter != nil {
		count, err := p.meter.count(ctx)
		if err != nil {
			return err
		}
		statements = &count
	}
	state, committed, units, err := p.session.snapshot(ctx)
	if err != nil {
		return err
	}
	p.quiet, err = json.Marshal(state)
	p.last = &checkpoint{Step: p.index, Committed: committed, InputUnits: units, Statements: statements}
	p.index++
	return err
}

func (p *protocol) final(w http.ResponseWriter, _ *http.Request) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.failed || p.quiet == nil {
		http.Error(w, "final state unavailable", http.StatusConflict)
		return
	}
	write(w, "application/json", p.quiet)
}
