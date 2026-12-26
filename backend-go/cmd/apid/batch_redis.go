package main

import (
	"errors"
	"net"
	"os"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func (b *batch) openRedis(selected registry) error {
	b.redisRequired = slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.needsRedis })
	host, port := os.Getenv("REDIS_DB_HOST"), os.Getenv("REDIS_DB_PORT")
	// The conversation list's Home negotiation reads Python's client markers when Redis is set.
	optional := slices.ContainsFunc(selected, usesRateLimiter) || slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.Declaration.Name == "conversations" })
	if !b.redisRequired && (host == "" || port == "" || !optional) {
		return nil
	}
	if host == "" || port == "" {
		return errors.New("REDIS_DB_HOST and REDIS_DB_PORT required")
	}
	tlsOn, tlsCA, err := redisx.TLSFromEnv(os.Getenv)
	if err != nil {
		return err
	}
	cfg := redisx.Config{Addr: net.JoinHostPort(host, port), Password: os.Getenv("REDIS_DB_PASSWORD"), TLS: tlsOn, TLSCA: tlsCA}
	b.redis, err = redisx.New(cfg)
	if err == nil && slices.ContainsFunc(selected, func(d UnitDescriptor) bool {
		return d.Declaration.Name == "mcp-hosted" || d.Declaration.Name == "agent-inbox"
	}) {
		cfg.MaxActive, cfg.CallTimeout = voiceCapacity, 52*time.Second
		b.voiceRedis, err = redisx.New(cfg)
	}
	return err
}

func (b *batch) closeRedis() error {
	var err error
	if b.voiceRedis != nil {
		err = b.voiceRedis.Close()
	}
	if b.redis != nil {
		err = errors.Join(err, b.redis.Close())
	}
	return err
}
