package main

import (
	"crypto/tls"
	"errors"
	"net/http"
	"strconv"
	"time"
)

type intakeConfig struct {
	port int
	cert string
	key  string
}

func (c *config) readIntakeConfig(lookup lookupEnv) error {
	rawPort, enabled := lookup("INTAKE_PORT")
	edgeKey, _ := lookup("GO_BATCH_SESSION_EDGE_KEY")
	if !enabled {
		if c.firestoreProject == prodFirestoreProject && edgeKey != "" {
			return errors.New("production Batch session runtime requires the TLS intake listener")
		}
		return nil
	}
	port, err := strconv.Atoi(rawPort)
	if err != nil || port < 1 || port > 65535 || port == c.healthPort || port == c.metricsPort || port == c.erase.port {
		return errors.New("INTAKE_PORT must be a distinct port between 1 and 65535")
	}
	cert, _ := lookup("INTAKE_TLS_CERT")
	key, _ := lookup("INTAKE_TLS_KEY")
	if cert == "" || key == "" || len(edgeKey) < 32 {
		return errors.New("batch intake requires TLS files and a session edge key")
	}
	c.intake = intakeConfig{port: port, cert: cert, key: key}
	return nil
}

func openIntakeServer(cfg intakeConfig, handler http.Handler) (tlsListener, error) {
	if cfg.port == 0 {
		return tlsListener{}, nil
	}
	if handler == nil {
		return tlsListener{}, errors.New("batch intake requires a session handler")
	}
	if _, err := tls.LoadX509KeyPair(cfg.cert, cfg.key); err != nil {
		return tlsListener{}, errors.New("could not load Batch intake TLS key pair")
	}
	mux := http.NewServeMux()
	mux.Handle("/internal/batch/", handler)
	server := newServer(cfg.port, mux)
	server.ReadTimeout, server.WriteTimeout = 35*time.Second, 35*time.Second
	server.TLSConfig = &tls.Config{
		MinVersion: tls.VersionTLS12,
		GetCertificate: func(*tls.ClientHelloInfo) (*tls.Certificate, error) {
			// cert-manager replaces the projected Secret on renewal.
			cert, err := tls.LoadX509KeyPair(cfg.cert, cfg.key)
			return &cert, err
		},
	}
	return tlsListener{server: server, name: "Batch intake"}, nil
}
