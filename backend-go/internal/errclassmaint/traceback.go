package errclassmaint

import (
	"maps"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
)

type header struct {
	position int
	text     string
}

type block struct {
	start Entry
	lines []string
	done  bool
}

type stitcher struct {
	out     []*Entry
	headers map[string]header
	pending map[string]*block
	blocks  []*block
}

func (s *stitcher) add(e Entry) {
	if e.Text == "" {
		s.out = append(s.out, &e)
		return
	}
	source := sourceKey(e.Resource.Labels)
	line := strings.TrimRight(e.Text, "\n")
	if strings.HasSuffix(line, tracebackStart) {
		s.start(source, line, e)
		return
	}
	if pending := s.pending[source]; pending != nil {
		last := excLine.MatchString(line)
		if last || frameLine.MatchString(line) || strings.HasPrefix(line, "    ") {
			pending.lines = append(pending.lines, line)
			if last {
				s.flush(source, e, pending)
			}
			return
		}
		s.flush(source, e, pending)
	}
	if levelLogger.MatchString(line) {
		s.headers[source] = header{position: len(s.out), text: line}
	} else {
		delete(s.headers, source)
	}
	s.out = append(s.out, &e)
}

func sourceKey(labels map[string]string) string {
	var key strings.Builder
	for _, name := range slices.Sorted(maps.Keys(labels)) {
		key.WriteString(strconv.Quote(name))
		key.WriteString(strconv.Quote(labels[name]))
	}
	return key.String()
}

func (s *stitcher) start(source, line string, e Entry) {
	pending := s.pending[source]
	if pending == nil {
		pending = &block{}
		s.pending[source] = pending
		s.blocks = append(s.blocks, pending)
	}
	// An unfinished block flushed at EOF carries only labels and text.
	pending.start = Entry{Resource: e.Resource}
	pending.lines = []string{line}
	if prev, ok := s.headers[source]; ok {
		s.out[prev.position] = nil
		pending.lines = []string{prev.text, line}
		delete(s.headers, source)
	}
}

func (s *stitcher) flush(source string, e Entry, pending *block) {
	e.Text = strings.Join(pending.lines, "\n")
	s.out = append(s.out, &e)
	pending.done = true
	delete(s.pending, source)
}

func observations(entries []Entry) []rules.Observation {
	s := stitcher{headers: make(map[string]header), pending: make(map[string]*block)}
	for _, entry := range entries {
		s.add(entry)
	}
	for _, pending := range s.blocks {
		if !pending.done && len(pending.lines) > 1 {
			entry := pending.start
			entry.Text = strings.Join(pending.lines, "\n")
			s.out = append(s.out, &entry)
		}
	}
	out := make([]rules.Observation, 0, len(s.out))
	for _, entry := range s.out {
		if entry != nil {
			out = append(out, feature(*entry))
		}
	}
	return out
}
