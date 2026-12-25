package seqsearch

import (
	"fmt"
	"maps"
	"slices"
	"strings"
)

// Model is what happened, as seen from outside the service: what the phone was told, what
// the transcribers and the notes model were asked and answered, what the person typed.
type Model struct {
	pieces map[[2]int]*piece
	edits  []edit
	// disturbed: some worker died or lost a write, which excuses a repeated send.
	disturbed bool
	live      map[int]bool
}

type piece struct {
	accepted           bool
	sends, vendorSends int
	excuses            int  // answers that allow one more send
	told               bool // a transcriber said the words
	heard              bool // and the service confirmed that it has them
	empty, failed      bool
}

type edit struct {
	title, token, person string
	conversation         string
}

// NewModel is a world where nothing happened yet.
func NewModel() *Model {
	return &Model{pieces: map[[2]int]*piece{}, live: map[int]bool{}}
}

func (m *Model) at(rec, n int) *piece {
	k := [2]int{rec, n}
	if m.pieces[k] == nil {
		m.pieces[k] = &piece{}
	}
	return m.pieces[k]
}

// Accepted records that the sender was told its piece is safe.
func (m *Model) Accepted(rec, n int) { m.at(rec, n).accepted = true }

// IsAccepted reports whether the sender was told so.
func (m *Model) IsAccepted(rec, n int) bool { return m.at(rec, n).accepted }

// Streamed records that a live recording wrote its provisional words.
func (m *Model) Streamed(rec int) { m.live[rec] = true }

// Disturbed records a worker that died or lost a write.
func (m *Model) Disturbed() { m.disturbed = true }

// Sent records that a transcriber took the piece for money.
func (m *Model) Sent(rec, n int, vendor bool) {
	p := m.at(rec, n)
	p.sends++
	if vendor {
		p.vendorSends++
	}
}

// Answered records what the transcriber did with a piece it took. Confirmed means that the
// service acknowledged the answer, so no later accident excuses losing it.
func (m *Model) Answered(rec, n int, how string, confirmed bool) {
	p := m.at(rec, n)
	switch how {
	case HearWords, HearTwice, HearLate:
		p.told = true
		p.heard = p.heard || confirmed
	case HearEmpty:
		p.empty = true
		p.excuses++ // a second transcriber may be asked about speech without words
	default:
		p.failed = true
		p.excuses++
	}
}

// Late records an answer that the service refused because it came too late.
func (m *Model) Late(rec, n int) {
	p := m.at(rec, n)
	p.failed = true
	p.excuses++
}

// Titled records the person's title.
func (m *Model) Titled(conversation, title string) {
	m.edits = slices.DeleteFunc(m.edits, func(e edit) bool { return e.title != "" && e.conversation == conversation })
	m.edits = append(m.edits, edit{conversation: conversation, title: title})
}

// Named records who the person said spoke a word.
func (m *Model) Named(token, person string) {
	m.edits = slices.DeleteFunc(m.edits, func(e edit) bool { return e.token == token })
	m.edits = append(m.edits, edit{token: token, person: person})
}

// Card is one conversation a person can open.
type Card struct {
	ID, Title string
	Busy      bool                // it says it is still being worked on
	Text      string              // every line, lower case
	People    map[string]string   // token -> person
	Noted     map[string]struct{} // tokens the last notes were made from; nil if none were
	NoteRuns  int                 // how often notes were made
}

// Has counts a token in the card's text.
func (c Card) Has(token string) int { return strings.Count(c.Text, token) }

// UploadState is what the phone reads about one piece.
type UploadState struct {
	Busy, Failed, Missing bool
	Shared                bool // one state for several pieces, so Failed may mean another one
}

// View is everything a person or phone can see once the system is quiet.
type View struct {
	Cards   []Card
	Uploads map[[2]int]UploadState
	// Again is the view after every piece that did not fail was sent once more.
	Again *View
}

// Broken is one promise that does not hold.
type Broken struct{ Promise, Detail string }

func (b Broken) String() string { return b.Promise + ": " + b.Detail }

// promise is one rule. To add one, append to promises.
type promise struct {
	name  string
	check func(*Model, View) []string
}

var promises = []promise{
	{"words-once", wordsOnce},
	{"true-reason", trueReason},
	{"nothing-stuck", nothingStuck},
	{"edits-survive", editsSurvive},
	{"pays-once", paysOnce},
	{"notes-cover-words", notesCoverWords},
	{"recordings-apart", recordingsApart},
	{"live-words-kept", liveWordsKept},
	{"repeat-changes-nothing", repeatChangesNothing},
}

// Check returns every broken promise in a stable order.
func Check(m *Model, v View) []Broken {
	var out []Broken
	for _, p := range promises {
		found := p.check(m, v)
		slices.Sort(found)
		for _, detail := range found {
			out = append(out, Broken{p.name, detail})
		}
	}
	return out
}

func (m *Model) each(fn func(rec, n int, p *piece)) {
	for _, k := range slices.SortedFunc(maps.Keys(m.pieces), func(a, b [2]int) int { return slices.Compare(a[:], b[:]) }) {
		fn(k[0], k[1], m.pieces[k])
	}
}

func seen(v View, token string) (count int, cards []Card) {
	for _, c := range v.Cards {
		if n := c.Has(token); n > 0 {
			count += n
			cards = append(cards, c)
		}
	}
	return count, cards
}

// shown counts where a person can read a piece. Once they have named a speaker of a
// recording, its provisional lines may stay as they are instead of the final words.
func (m *Model) shown(v View, rec, n int) int {
	count, _ := seen(v, Token(rec, n))
	provisional, _ := seen(v, LiveToken(rec, n))
	annotated := slices.ContainsFunc(m.edits, func(e edit) bool {
		return strings.HasPrefix(e.token, fmt.Sprintf("rec%dpiece", rec)) || strings.HasPrefix(e.token, fmt.Sprintf("live%dpiece", rec))
	})
	if count > 0 || annotated {
		return count + provisional
	}
	return count
}

// Words that reached the service are on exactly one card, once.
func wordsOnce(m *Model, v View) (out []string) {
	m.each(func(rec, n int, p *piece) {
		count := m.shown(v, rec, n)
		switch {
		case count > 1:
			out = append(out, fmt.Sprintf("%s is shown %d times", Token(rec, n), count))
		case count == 0 && p.accepted && (p.heard || p.told && !m.disturbed):
			out = append(out, fmt.Sprintf("%s was heard and is on no card", Token(rec, n)))
		}
	})
	return out
}

// A piece whose words are not shown has a state that says truly why.
func trueReason(m *Model, v View) (out []string) {
	m.each(func(rec, n int, p *piece) {
		state, known := v.Uploads[[2]int{rec, n}]
		count := m.shown(v, rec, n)
		if !p.accepted || !known || state.Busy {
			return // nothingStuck owns Busy
		}
		token := Token(rec, n)
		switch {
		case state.Missing:
			out = append(out, token+" was accepted and is unknown now")
		case state.Failed && !state.Shared && count > 0:
			out = append(out, token+" is shown but reported as failed")
		case state.Failed && !state.Shared && !p.failed && !m.disturbed:
			out = append(out, token+" is reported as failed but nothing failed")
		case !state.Failed && count == 0 && !Silent(rec, n) && !p.empty:
			out = append(out, token+" is reported as done, has no words, and no transcriber said so")
		}
	})
	return out
}

func nothingStuck(m *Model, v View) (out []string) {
	for _, c := range v.Cards {
		if c.Busy {
			out = append(out, "a card with "+describe(c)+" says it is in progress")
		}
	}
	m.each(func(rec, n int, p *piece) {
		if p.accepted && v.Uploads[[2]int{rec, n}].Busy {
			out = append(out, Token(rec, n)+" is reported as in progress")
		}
	})
	return out
}

func editsSurvive(m *Model, v View) (out []string) {
	for _, e := range m.edits {
		if e.title != "" {
			i := slices.IndexFunc(v.Cards, func(c Card) bool { return c.ID == e.conversation })
			if i < 0 {
				out = append(out, "a renamed card is gone")
			} else if v.Cards[i].Title != e.title {
				out = append(out, fmt.Sprintf("a title %q became %q", e.title, v.Cards[i].Title))
			}
			continue
		}
		for _, c := range v.Cards {
			if c.Has(e.token) > 0 && c.People[e.token] != e.person {
				out = append(out, fmt.Sprintf("the speaker of %s became %q", e.token, c.People[e.token]))
			}
		}
	}
	return out
}

// A repeat without a failure pays nobody. A vendor hears a piece at most twice ever, which
// the session store's README states.
func paysOnce(m *Model, _ View) (out []string) {
	m.each(func(rec, n int, p *piece) {
		if p.sends > 1+p.excuses && !m.disturbed {
			out = append(out, fmt.Sprintf("%s was sent %d times after %d failures", Token(rec, n), p.sends, p.excuses))
		}
		if p.vendorSends > 2 {
			out = append(out, fmt.Sprintf("%s was sold to vendors %d times", Token(rec, n), p.vendorSends))
		}
	})
	return out
}

// The last notes of a card were made after its last words arrived.
func notesCoverWords(m *Model, v View) (out []string) {
	for _, c := range v.Cards {
		m.each(func(rec, n int, _ *piece) {
			token := Token(rec, n)
			if _, noted := c.Noted[token]; c.Has(token) > 0 && !noted {
				out = append(out, fmt.Sprintf("the notes of a card never saw %s (any notes: %v)", token, c.Noted != nil))
			}
		})
	}
	return out
}

func recordingsApart(_ *Model, v View) (out []string) {
	for _, c := range v.Cards {
		var recs []int
		for rec := range Recordings {
			if strings.Contains(c.Text, fmt.Sprintf("rec%dpiece", rec)) || strings.Contains(c.Text, fmt.Sprintf("live%dpiece", rec)) {
				recs = append(recs, rec)
			}
		}
		if len(recs) > 1 {
			out = append(out, fmt.Sprintf("one card holds recordings %v", recs))
		}
	}
	return out
}

// A streamed stretch that no accepted piece covers keeps its provisional words.
func liveWordsKept(m *Model, v View) (out []string) {
	for rec := range Recordings {
		for n := range Pieces {
			if count, _ := seen(v, LiveToken(rec, n)); m.live[rec] && !m.IsAccepted(rec, n) && m.at(rec, n).sends == 0 && count != 1 {
				out = append(out, fmt.Sprintf("%s is shown %d times", LiveToken(rec, n), count))
			}
		}
	}
	return out
}

func repeatChangesNothing(_ *Model, v View) (out []string) {
	if v.Again == nil {
		return nil
	}
	if a, b := len(v.Cards), len(v.Again.Cards); a != b {
		return []string{fmt.Sprintf("sending again turned %d cards into %d", a, b)}
	}
	for i, c := range v.Cards {
		after := v.Again.Cards[i]
		switch {
		case c.Text != after.Text || c.Title != after.Title || c.Busy != after.Busy:
			out = append(out, "sending again changed a card with "+describe(c))
		case c.NoteRuns != after.NoteRuns:
			out = append(out, "sending again remade the notes of a card with "+describe(c))
		}
	}
	return out
}

func describe(c Card) string {
	var words []string
	for rec := range Recordings {
		for n := range Pieces {
			for _, token := range []string{Token(rec, n), LiveToken(rec, n)} {
				if c.Has(token) > 0 {
					words = append(words, token)
				}
			}
		}
	}
	if len(words) == 0 {
		return "no words"
	}
	return strings.Join(words, ",")
}
