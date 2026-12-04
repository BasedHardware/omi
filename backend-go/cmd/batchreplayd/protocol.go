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
	replay        *kernel
	meter         *statementMeter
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
}

type stepRequest struct {
	Step struct {
		batchstub.Step
		Case *batchstub.Case `json:"case"`
	} `json:"step"`
}

func (p *protocol) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /replay/v1/step", p.step)
	mux.HandleFunc("GET /replay/v1/checkpoint", p.checkpoint)
	mux.HandleFunc("GET /replay/v1/records", p.records)
	return mux
}

func (p *protocol) step(w http.ResponseWriter, req *http.Request) {
	p.mu.Lock()
	defer p.mu.Unlock()
	var input stepRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, req.Body, 4<<20))
	if err := decoder.Decode(&input); err != nil || decoder.Decode(new(json.RawMessage)) != io.EOF || p.failed {
		http.Error(w, "invalid replay request", http.StatusBadRequest)
		return
	}
	ctx, cancel := context.WithTimeout(req.Context(), 28*time.Second)
	defer cancel()
	err := p.apply(ctx, input)
	if err != nil {
		p.failed = true
		slog.Error("replay step failed", "index", p.index)
		http.Error(w, "replay step failed", http.StatusUnprocessableEntity)
		return
	}
	write(w, "application/json", []byte("{}\n"))
}

func (p *protocol) apply(ctx context.Context, input stepRequest) error {
	if input.Step.Do == "init" {
		if p.initialized || p.replay == nil || input.Step.Case == nil {
			return errors.New("expected one case")
		}
		c := input.Step.Case
		timeline, err := loadFixture(p.fixtures, c.Timeline())
		if err != nil {
			return err
		}
		p.replay.KernelCorpus, err = batchstub.OpenKernelCorpus(*c, timeline, p.sha)
		p.initialized = err == nil
		return err
	}
	if !p.initialized || input.Step.Case != nil {
		return errors.New("expected case initialization")
	}
	if err := p.replay.Step(ctx, input.Step.Step, p.index); err != nil {
		return err
	}
	if input.Step.Do == "checkpoint" {
		statements, err := p.meter.count(ctx)
		if err != nil {
			return err
		}
		p.last = &checkpoint{Step: p.index, Records: p.replay.Count(), Committed: p.replay.committed, Statements: statements}
	}
	p.index++
	return nil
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

func (p *protocol) records(w http.ResponseWriter, _ *http.Request) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.last == nil || p.last.Step != p.index-1 || p.failed {
		http.Error(w, "records require a checkpoint", http.StatusConflict)
		return
	}
	data, err := p.replay.JSONL()
	if err != nil || len(data) > 32<<20 {
		http.Error(w, "records unavailable", http.StatusInternalServerError)
		return
	}
	write(w, "application/x-ndjson", data)
}

func write(w http.ResponseWriter, media string, data []byte) {
	w.Header().Set("Content-Type", media)
	if _, err := w.Write(data); err != nil {
		slog.Error("could not write replay response")
	}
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
	data, err = root.ReadFile(key + ".json")
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(data)
	if hex.EncodeToString(sum[:]) != expected {
		return nil, errors.New("fixture digest mismatch")
	}
	return data, nil
}
