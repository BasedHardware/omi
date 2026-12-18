package main

import (
	"context"
	"encoding/json"
	"errors"
	"os/exec"
	"strings"
	"time"
)

func ownerCorpusHostAllowed(selfName func() string, ci bool) error {
	if ci {
		return errors.New("owner corpora are disabled in CI")
	}
	tailscaleLabel, _, _ := strings.Cut(selfName(), ".")
	if tailscaleLabel != "davids-macbook-pro-2026" {
		return errors.New("owner corpora require the M5 Tailscale identity davids-macbook-pro-2026")
	}
	return nil
}

func tailscaleSelfName() string {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	output, err := exec.CommandContext(ctx, "tailscale", "status", "--json").Output()
	if err != nil {
		return ""
	}
	var status struct {
		Self struct {
			DNSName string `json:"DNSName"`
		} `json:"Self"`
	}
	if err := json.Unmarshal(output, &status); err != nil {
		return ""
	}
	return status.Self.DNSName
}
