package main

import (
	"errors"
	"net"
	"os"
	"slices"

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
	b.redis, err = redisx.New(redisx.Config{Addr: net.JoinHostPort(host, port), Password: os.Getenv("REDIS_DB_PASSWORD"), TLS: tlsOn, TLSCA: tlsCA})
	return err
}
