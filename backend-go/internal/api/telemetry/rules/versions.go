package rules

import "strings"

// version is _parse_version's result: three semantic parts, a build and whether the text
// carried one.
type version struct {
	semantic [3]int64
	build    int64
	hasBuild bool
}

// parseVersion is _parse_version (backend/database/announcements.py): "1.0.10+240" or
// "v2.1.5". A text whose dotted parts are not all integers is version zero with no build.
func parseVersion(text string) version {
	if text == "" {
		return version{}
	}
	text = strings.TrimLeft(text, "v")
	out := version{}
	if head, build, found := strings.Cut(text, "+"); found {
		text, out.hasBuild = head, true
		if value, ok := PythonInt(build); ok {
			out.build = value
		}
	}
	parts := strings.Split(text, ".")
	for index, part := range parts {
		value, ok := PythonInt(part)
		if !ok {
			return version{}
		}
		if index < len(out.semantic) {
			out.semantic[index] = value
		}
	}
	return out
}

// CompareVersions is compare_versions: -1, 0 or 1. Builds are compared only when both
// versions carry one, so "1.0.10" equals "1.0.10+240".
func CompareVersions(a, b string) int {
	left, right := parseVersion(a), parseVersion(b)
	for index := range left.semantic {
		if left.semantic[index] != right.semantic[index] {
			return sign(left.semantic[index] - right.semantic[index])
		}
	}
	if !left.hasBuild || !right.hasBuild {
		return 0
	}
	return sign(left.build - right.build)
}

func sign(delta int64) int {
	switch {
	case delta < 0:
		return -1
	case delta > 0:
		return 1
	default:
		return 0
	}
}

// versionAfter orders by _version_tuple (semantic parts, then build), newest first.
func versionAfter(a, b string) bool {
	left, right := parseVersion(a), parseVersion(b)
	for index := range left.semantic {
		if left.semantic[index] != right.semantic[index] {
			return left.semantic[index] > right.semantic[index]
		}
	}
	return left.build > right.build
}
