package main

import (
	"errors"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Match workerd and maintd. An empty database would silently select (default).
func primaryFirestoreConfig(project, emulator string) (docstore.Config, error) {
	cfg := docstore.Config{Project: project, Emulator: emulator}
	database := strings.TrimSpace(os.Getenv("FIRESTORE_DATABASE_ID"))
	if project == "based-hardware" && emulator == "" {
		if database != "omi-uc1" {
			return docstore.Config{}, errors.New("FIRESTORE_DATABASE_ID must be omi-uc1 in based-hardware")
		}
		cfg.Database = database
	} else if database != "" && database != "(default)" {
		return docstore.Config{}, errors.New("FIRESTORE_DATABASE_ID names an unsupported database for FIRESTORE_PROJECT")
	}
	return cfg, nil
}

func shutdownTimeout() (time.Duration, error) {
	raw, set := os.LookupEnv("SHUTDOWN_SECONDS")
	if !set {
		return 8 * time.Second, nil
	}
	seconds, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil || seconds < 5 || seconds > 300 {
		return 0, errors.New("SHUTDOWN_SECONDS must be between 5 and 300")
	}
	return time.Duration(seconds) * time.Second, nil
}
