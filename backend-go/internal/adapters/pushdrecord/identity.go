package pushdrecord

import (
	"errors"
	"strconv"
	"strings"
)

// ErrIdentity means the pod or process start clock is unavailable.
var ErrIdentity = errors.New("pushdrecord: invalid producer identity")

// Producer identifies one pushd process across pod restarts.
type Producer struct {
	Pod       string
	StartedAt float64
}

// LinuxProducer derives the producer clock from /proc/stat and /proc/self/stat.
// Linux reports the latter in USER_HZ (100 on the pushd Linux architectures).
// The caller reads both files at startup and refuses custody if either fails.
func LinuxProducer(pod, systemStat, selfStat string) (Producer, error) {
	var boot float64
	for line := range strings.SplitSeq(systemStat, "\n") {
		if value, ok := strings.CutPrefix(line, "btime "); ok {
			boot = parseNumber(value)
			break
		}
	}
	// comm (field 2) can contain spaces and parentheses.
	end := strings.LastIndexByte(selfStat, ')')
	if strings.TrimSpace(pod) == "" || boot <= 0 || end < 0 {
		return Producer{}, ErrIdentity
	}
	fields := strings.Fields(selfStat[end+1:])
	if len(fields) <= 19 {
		return Producer{}, ErrIdentity
	}
	ticks, err := strconv.ParseUint(fields[19], 10, 64) // starttime, field 22
	if err != nil || ticks == 0 {
		return Producer{}, ErrIdentity
	}
	return Producer{Pod: pod, StartedAt: boot + float64(ticks)/100}, nil
}
