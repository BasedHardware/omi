package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5/pgxpool"
)

// sessionPools are one replica's Postgres connections for sessions.
type sessionPools struct {
	sessions *pgxpool.Pool
	// Admission holds a per-owner privacy transaction while intake uses the
	// session pool, so the two cannot exhaust each other's connections.
	privacy *pgxpool.Pool
	// Deletion checks run before and after every vendor call, and the leading
	// replica's fleet-wide counts hold session connections for minutes at a time.
	checks *pgxpool.Pool
}

func openSessionPools(ctx context.Context, databaseURL string) (sessionPools, error) {
	cfg, err := pgxpool.ParseConfig(databaseURL)
	if err != nil {
		return sessionPools{}, errors.New("could not read the session Postgres address")
	}
	checks := cfg.Copy()
	checks.MinConns, checks.MaxConns = 1, 2
	sessionPool, sessionErr := pgxpool.NewWithConfig(ctx, cfg)
	privacyPool, privacyErr := pgxpool.NewWithConfig(ctx, cfg.Copy())
	checkPool, checkErr := pgxpool.NewWithConfig(ctx, checks)
	pools := sessionPools{sessions: sessionPool, privacy: privacyPool, checks: checkPool}
	if errors.Join(sessionErr, privacyErr, checkErr) != nil {
		pools.close()
		return sessionPools{}, errors.New("could not open the session Postgres pools")
	}
	return pools, nil
}

func (p sessionPools) close() {
	for _, pool := range []*pgxpool.Pool{p.sessions, p.privacy, p.checks} {
		if pool != nil {
			pool.Close()
		}
	}
}
