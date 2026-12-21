package main

import (
	"crypto/sha256"
	jsonv2 "encoding/json/v2"
	"io"
	"os"
	"path/filepath"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// A read-only deployment artifact. It carries no credentials or account IDs.
const policyPath = "/etc/listend/direct-policy.json"

type directPolicy struct {
	SonioxReplay      *soniox.Policy `json:"soniox_replay"`
	Fresh             freshSnapshot  `json:"fresh"`
	Version           int            `json:"version"`
	Project           string         `json:"project"`
	Database          string         `json:"database"`
	Stage             string         `json:"stage"`
	IssuedAt          time.Time      `json:"issued_at"`
	ExpiresAt         time.Time      `json:"expires_at"`
	ProducerReconnect bool           `json:"producer_reconnect"`
	DirectoryRouting  string         `json:"directory_routing"`
	AccountCutover    string         `json:"account_cutover"`
}

type policyPin struct {
	path   string
	digest [sha256.Size]byte
	policy directPolicy
}

func policyBytes(name string) ([]byte, bool) {
	const limit = 16 << 10
	f, err := os.Open(filepath.Clean(name))
	if err != nil {
		return nil, false
	}
	defer closeQuietly(f)
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	return data, err == nil && len(data) <= limit
}

func (p directPolicy) validAt(now time.Time) bool {
	return !p.IssuedAt.IsZero() && !now.Before(p.IssuedAt) && now.Before(p.ExpiresAt)
}

func loadPolicy(name string, storeProject, database string, now time.Time) (policyPin, bool) {
	var doc directPolicy
	data, ok := policyBytes(name)
	if !ok || jsonv2.Unmarshal(data, &doc, jsonv2.RejectUnknownMembers(true)) != nil ||
		(doc.SonioxReplay != nil && !doc.SonioxReplay.Valid()) ||
		doc.Version != 2 || !doc.Fresh.compatible() || !doc.validAt(now) || !doc.ProducerReconnect ||
		doc.DirectoryRouting != "off" || doc.AccountCutover != "off" ||
		storeProject == "" || doc.Project != storeProject || database == "" || doc.Database != database ||
		!slices.Contains([]string{"prod", "dev", "local", "offline"}, doc.Stage) ||
		doc.Stage != os.Getenv("OMI_ENV_STAGE") || (storeProject == "based-hardware" && doc.Stage != "prod") ||
		!slices.Contains([]string{"", doc.Stage}, os.Getenv("OMI_DEPLOYMENT")) {
		return policyPin{}, false
	}
	return policyPin{path: name, digest: sha256.Sum256(data), policy: doc}, true
}

// Never combine a rotated policy with adapters prepared from a prior one.
// Existing sockets keep their owner and drain normally.
func (p policyPin) current(now time.Time) bool {
	if !p.policy.validAt(now) {
		return false
	}
	data, ok := policyBytes(p.path)
	return ok && sha256.Sum256(data) == p.digest
}

func (s *server) directAvailable() bool {
	return s.directPercent > 0 && s.prepareBatch != nil && s.verifier != nil &&
		s.model != nil && s.policy.current(s.wall.Now())
}
