package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/shadowsink"
)

func writeReport(ctx context.Context, out io.Writer, sink *shadowsink.Sink) error {
	summary, err := sink.Report(ctx)
	if err != nil {
		return errors.New("shadow report unavailable")
	}
	encoder := json.NewEncoder(out)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(summary); err != nil {
		return errors.New("cannot write shadow report")
	}
	return nil
}
