package batchobjects

import "strings"

func heldPrefix(staging string) string {
	return strings.Replace(staging, "/session-staging/owners/", "/session-held/owners/", 1)
}
