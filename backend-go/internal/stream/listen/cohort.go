// Package listen is the listen edge stream family: the session that sits between a
// /v4/listen client and the Python handler. Today it holds the rollout cohort; the session,
// its ports and its Session token follow in later changes. lep is the wire codec and rules
// the pure decisions.
package listen

import (
	"crypto/sha256"
	"encoding/binary"
)

// CohortSalt names the edge rollout. It is part of the contract: renaming it reassigns
// every user.
const CohortSalt = "listend_edge_v1"

// Bucket places a user in [0, 100): the first four bytes of SHA-256(salt + ":" + uid), big
// endian, divided by 2^32 and multiplied by 100. It equals the backend's
// config.policy.batch.cohort_bucket(uid, salt) with its defaults, so Python and Go agree on
// every user. The arithmetic is the same IEEE-754 operations in the same order.
func Bucket(uid, salt string) float64 {
	sum := sha256.Sum256([]byte(salt + ":" + uid))
	return float64(binary.BigEndian.Uint32(sum[:4])) / (1 << 32) * 100
}

// InCohort says whether a user's session may use the edge at the given rollout percent.
func InCohort(uid string, percent float64) bool {
	return Bucket(uid, CohortSalt) < percent
}
