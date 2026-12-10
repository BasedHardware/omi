package main

import (
	"slices"
	"strings"
)

// apiDir holds the HTTP units: internal/api/<unit>.
const apiDir = "api"

// apixPackage is the one HTTP shell every unit mounts on. It is the only platform package,
// besides clock and crypt, that an API unit may import.
const apixPackage = "internal/platform/apix"

// apiUnit returns an API package's unit root, internal/api/<unit>.
func apiUnit(dir string) string {
	return strings.Join(strings.Split(dir, "/")[:3], "/")
}

// apiJobApart is why an API unit and a job or stream family never import each other.
const apiJobApart = "an API unit and a job or stream family do not import each other: a request never does " +
	"work that outlives it, so a request that must start durable work calls a port and the adapter enqueues"

// apiExternal is the family rule for imports from outside the module, applied to an API unit.
// The banned standard library is the family's; net covers net/http, so a handler never sees
// an http.Request or an http.ResponseWriter.
func apiExternal(test, stdlib bool, imported string) string {
	if test {
		return ""
	}
	if !stdlib {
		return "an API unit reaches the outside world through a port the binary fills in, never a client library"
	}
	for _, banned := range familyBanned {
		if imported == banned || strings.HasPrefix(imported, banned+"/") {
			return "an API unit does no I/O itself and never sees net/http: the shell in apix decodes, the " +
				"unit decides, an adapter acts; declare a port"
		}
	}
	return ""
}

// apiImport is familyImport for an API unit, whose subtree is internal/api/<unit>. It may
// import the shell, clock and crypt. It may not import the queue: a request holds no job, and
// work that must outlive the request is admitted by an adapter behind a port.
func apiImport(dir, target string, to role) string {
	unit := apiUnit(dir)
	switch {
	case target == unit || strings.HasPrefix(target, unit+"/"):
		return ""
	case target == apixPackage:
		return ""
	case slices.Contains(familyPlatform, target):
		return ""
	case to == roleAPI:
		return "API units do not import each other: one unit, one directory; a unit that needs another's " +
			"documents declares its own port and the binary passes the adapter in"
	case to == roleQueue:
		return "an API unit holds no queue job; a request that must start durable work calls a port and the adapter enqueues"
	case to == roleFamily, to == roleStream:
		return apiJobApart
	case to == rolePlatform:
		return "an API unit uses only apix, clock and crypt from platform; anything that does I/O comes through a port"
	default:
		return "an API unit declares the ports it needs and the binary passes the adapter in"
	}
}
