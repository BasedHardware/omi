package main

import (
	"errors"
	"math"
	"net/url"
	"os"
	"strconv"
)

type config struct {
	upstream      url.URL
	percent       float64
	directPercent float64
	modelPath     string
	project       string
}

func readConfig() (config, error) {
	upstream, err := url.Parse(os.Getenv("LISTEND_UPSTREAM"))
	if err != nil || (upstream.Scheme != "ws" && upstream.Scheme != "wss") ||
		upstream.Hostname() == "" || upstream.User != nil ||
		(upstream.Path != "" && upstream.Path != "/") || upstream.ForceQuery ||
		upstream.RawQuery != "" || upstream.Fragment != "" {
		return config{}, errors.New("LISTEND_UPSTREAM must be a ws or wss origin")
	}
	cfg := config{upstream: *upstream, project: os.Getenv("LISTEND_FIREBASE_PROJECT"), modelPath: os.Getenv("LISTEND_MODEL")}
	if raw := os.Getenv("LISTEND_EDGE_PERCENT"); raw != "" {
		cfg.percent, err = strconv.ParseFloat(raw, 64)
		if err != nil || math.IsNaN(cfg.percent) || cfg.percent < 0 || cfg.percent > 100 {
			return config{}, errors.New("LISTEND_EDGE_PERCENT must be a number between 0 and 100")
		}
	}
	if raw := os.Getenv("LISTEND_DIRECT_PERCENT"); raw != "" {
		cfg.directPercent, err = strconv.ParseFloat(raw, 64)
		if err != nil || math.IsNaN(cfg.directPercent) || cfg.directPercent < 0 || cfg.directPercent > 100 {
			return config{}, errors.New("LISTEND_DIRECT_PERCENT must be a number between 0 and 100")
		}
	}
	if cfg.percent > 0 && cfg.modelPath == "" {
		return config{}, errors.New("LISTEND_MODEL is required when edge audio is enabled")
	}
	return cfg, nil
}
