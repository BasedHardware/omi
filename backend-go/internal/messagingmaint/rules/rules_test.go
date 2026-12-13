package rules_test

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
)

func at(text string) time.Time {
	parsed, err := time.Parse(time.RFC3339, text)
	if err != nil {
		panic(err)
	}
	return parsed
}

const nowText = "2026-12-10T21:17:00Z"

func TestRetentionRefusesAnythingBelowTheFloorOfSevenDays(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		days int
		ok   bool
	}{
		"the default of thirty days is accepted": {30, true},
		"exactly the floor is accepted":          {7, true},
		"one day under the floor is refused":     {6, false},
		"one day is refused":                     {1, false},
		"zero is refused":                        {0, false},
		"a negative value is refused":            {-30, false},
		"a long retention is accepted":           {365, true},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			got, err := rules.NewRetention(tc.days)
			if tc.ok != (err == nil) {
				t.Fatalf("NewRetention(%d) error = %v, want ok=%v", tc.days, err, tc.ok)
			}
			if !tc.ok && !errors.Is(err, rules.ErrBelowFloor) {
				t.Fatalf("NewRetention(%d) error = %v, want ErrBelowFloor", tc.days, err)
			}
			if tc.ok && got.Days() != tc.days {
				t.Fatalf("Days() = %d, want %d", got.Days(), tc.days)
			}
		})
	}
}

func TestParseRetention(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		raw  string
		set  bool
		days int
		err  error
	}{
		"unset means the default of thirty":        {"", false, 30, nil},
		"a configured value is used":               {"45", true, 45, nil},
		"surrounding space is ignored":             {" 30\n", true, 30, nil},
		"the floor itself is accepted":             {"7", true, 7, nil},
		"below the floor is refused":               {"6", true, 0, rules.ErrBelowFloor},
		"zero is refused":                          {"0", true, 0, rules.ErrBelowFloor},
		"set but empty is refused, not defaulted":  {"", true, 0, rules.ErrNotANumber},
		"a fraction is refused":                    {"7.5", true, 0, rules.ErrNotANumber},
		"a word is refused":                        {"thirty", true, 0, rules.ErrNotANumber},
		"a value with a unit is refused":           {"30d", true, 0, rules.ErrNotANumber},
		"an unset value ignores whatever raw says": {"3", false, 30, nil},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			got, err := rules.ParseRetention(tc.raw, tc.set)
			if !errors.Is(err, tc.err) {
				t.Fatalf("ParseRetention(%q, %v) error = %v, want %v", tc.raw, tc.set, err, tc.err)
			}
			if tc.err == nil && got.Days() != tc.days {
				t.Fatalf("Days() = %d, want %d", got.Days(), tc.days)
			}
		})
	}
}

func TestCutoffIsWholeDaysBeforeNowAndNeverLessThanTheFloor(t *testing.T) {
	t.Parallel()
	now := at(nowText)
	thirty, err := rules.NewRetention(30)
	if err != nil {
		t.Fatal(err)
	}
	if got, want := thirty.Cutoff(now), at("2026-11-10T21:17:00Z"); !got.Equal(want) {
		t.Errorf("30 days: cutoff = %v, want %v", got, want)
	}
	floor, err := rules.NewRetention(rules.Floor)
	if err != nil {
		t.Fatal(err)
	}
	if got, want := floor.Cutoff(now), at("2026-12-03T21:17:00Z"); !got.Equal(want) {
		t.Errorf("floor: cutoff = %v, want %v", got, want)
	}
	var unset rules.Retention
	if got, want := unset.Cutoff(now), thirty.Cutoff(now); !got.Equal(want) {
		t.Errorf("zero value: cutoff = %v, want the default %v", got, want)
	}
	for days := -5; days < 400; days++ {
		retention, err := rules.NewRetention(days)
		if err != nil {
			continue
		}
		if newest := now.Add(-rules.Floor * 24 * time.Hour); retention.Cutoff(now).After(newest) {
			t.Fatalf("%d days: cutoff %v is inside the floor window", days, retention.Cutoff(now))
		}
	}
}

func TestProofVerdict(t *testing.T) {
	t.Parallel()
	now := at(nowText)
	cases := map[string]struct {
		facts rules.ProofFacts
		want  rules.Verdict
	}{
		"expired a second ago is removed":              {rules.ProofFacts{Owner: "uid-test-a", ExpiresAt: now.Add(-time.Second)}, rules.Remove},
		"expiring exactly now is removed":              {rules.ProofFacts{Owner: "uid-test-a", ExpiresAt: now}, rules.Remove},
		"expiring in one second is kept":               {rules.ProofFacts{Owner: "uid-test-a", ExpiresAt: now.Add(time.Second)}, rules.KeepRecent},
		"expired long ago is removed":                  {rules.ProofFacts{Owner: "uid-test-a", ExpiresAt: now.Add(-400 * 24 * time.Hour)}, rules.Remove},
		"no expiry is kept":                            {rules.ProofFacts{Owner: "uid-test-a"}, rules.KeepRecent},
		"expired without an owner is kept and counted": {rules.ProofFacts{ExpiresAt: now.Add(-time.Hour)}, rules.KeepMalformed},
		"unexpired without an owner is simply recent":  {rules.ProofFacts{ExpiresAt: now.Add(time.Hour)}, rules.KeepRecent},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Proof(tc.facts, now); got != tc.want {
				t.Fatalf("Proof = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestIdentityVerdict(t *testing.T) {
	t.Parallel()
	cutoff := at("2026-11-10T21:17:00Z")
	silent := rules.IdentityFacts{Exists: true, LastInboundAt: cutoff.Add(-time.Hour)}
	with := func(change func(*rules.IdentityFacts)) rules.IdentityFacts {
		facts := silent
		change(&facts)
		return facts
	}
	cases := map[string]struct {
		facts rules.IdentityFacts
		want  rules.Verdict
	}{
		"inactive, unlinked and silent past the cutoff is removed": {silent, rules.Remove},
		"last heard exactly at the cutoff is removed":              {with(func(f *rules.IdentityFacts) { f.LastInboundAt = cutoff }), rules.Remove},
		"last heard one second after the cutoff is kept":           {with(func(f *rules.IdentityFacts) { f.LastInboundAt = cutoff.Add(time.Second) }), rules.KeepRecent},
		"never heard from (no timestamp) is kept":                  {with(func(f *rules.IdentityFacts) { f.LastInboundAt = time.Time{} }), rules.KeepRecent},
		"an active identity is kept however silent":                {with(func(f *rules.IdentityFacts) { f.Active = true }), rules.KeepActive},
		"an identity that names an account is kept":                {with(func(f *rules.IdentityFacts) { f.Linked = true }), rules.KeepLinked},
		"a running inbox row keeps the identity":                   {with(func(f *rules.IdentityFacts) { f.Running = true }), rules.KeepRunning},
		"active wins over linked":                                  {with(func(f *rules.IdentityFacts) { f.Active, f.Linked = true, true }), rules.KeepActive},
		"recent wins over running":                                 {with(func(f *rules.IdentityFacts) { f.Running, f.LastInboundAt = true, cutoff.Add(time.Minute) }), rules.KeepRecent},
		"an identity deleted since the query is gone":              {rules.IdentityFacts{}, rules.Gone},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Identity(tc.facts, cutoff); got != tc.want {
				t.Fatalf("Identity = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestInboxVerdict(t *testing.T) {
	t.Parallel()
	cutoff := at("2026-11-10T21:17:00Z")
	const row = "channel_identities/identity-test-a/inbox/row-test-1"
	cases := map[string]struct {
		facts rules.InboxFacts
		want  rules.Verdict
	}{
		"done before the cutoff is removed":             {rules.InboxFacts{Path: row, Status: "done", DoneAt: cutoff.Add(-time.Second)}, rules.Remove},
		"done exactly at the cutoff is removed":         {rules.InboxFacts{Path: row, Status: "done", DoneAt: cutoff}, rules.Remove},
		"done one second after the cutoff is kept":      {rules.InboxFacts{Path: row, Status: "done", DoneAt: cutoff.Add(time.Second)}, rules.KeepRecent},
		"done with no completion time is kept":          {rules.InboxFacts{Path: row, Status: "done"}, rules.KeepRecent},
		"a pending row is kept however old":             {rules.InboxFacts{Path: row, Status: "pending", DoneAt: cutoff.Add(-time.Hour)}, rules.KeepRecent},
		"a running row is kept however old":             {rules.InboxFacts{Path: row, Status: "running", DoneAt: cutoff.Add(-time.Hour)}, rules.KeepRecent},
		"an expired row is kept until it is done":       {rules.InboxFacts{Path: row, Status: "expired", DoneAt: cutoff.Add(-time.Hour)}, rules.KeepRecent},
		"an inbox under a user document is foreign":     {rules.InboxFacts{Path: "users/uid-test-a/inbox/row-test-1", Status: "done", DoneAt: cutoff.Add(-time.Hour)}, rules.KeepForeign},
		"an inbox under another root is foreign":        {rules.InboxFacts{Path: "channel_identities_v2/x/inbox/y", Status: "done", DoneAt: cutoff.Add(-time.Hour)}, rules.KeepForeign},
		"a root collection named inbox is foreign":      {rules.InboxFacts{Path: "inbox/row-test-1", Status: "done", DoneAt: cutoff.Add(-time.Hour)}, rules.KeepForeign},
		"foreign is decided before status or age":       {rules.InboxFacts{Path: "users/uid-test-a/inbox/row-test-1", Status: "pending"}, rules.KeepForeign},
		"an album row under an identity is still owned": {rules.InboxFacts{Path: "channel_identities/identity-test-a/inbox/album-test-1", Status: "done", DoneAt: cutoff.Add(-time.Hour)}, rules.Remove},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Inbox(tc.facts, cutoff); got != tc.want {
				t.Fatalf("Inbox = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestWaitlistVerdict(t *testing.T) {
	t.Parallel()
	now := at(nowText)
	const entry = "users/uid-test-a/channel_waitlist/imessage"
	cases := map[string]struct {
		facts rules.WaitlistFacts
		want  rules.Verdict
		owner string
	}{
		"expired a second ago is removed for its owner": {rules.WaitlistFacts{Path: entry, ExpiresAt: now.Add(-time.Second)}, rules.Remove, "uid-test-a"},
		"expiring exactly now is removed":               {rules.WaitlistFacts{Path: entry, ExpiresAt: now}, rules.Remove, "uid-test-a"},
		"expiring in one second is kept":                {rules.WaitlistFacts{Path: entry, ExpiresAt: now.Add(time.Second)}, rules.KeepRecent, ""},
		"no expiry is kept":                             {rules.WaitlistFacts{Path: entry}, rules.KeepRecent, ""},
		"an entry outside a user document is foreign":   {rules.WaitlistFacts{Path: "channel_waitlist/imessage", ExpiresAt: now.Add(-time.Hour)}, rules.KeepForeign, ""},
		"an entry nested deeper than a user is foreign": {rules.WaitlistFacts{Path: "users/uid-test-a/x/y/channel_waitlist/imessage", ExpiresAt: now.Add(-time.Hour)}, rules.KeepForeign, ""},
		"an entry under another root is foreign":        {rules.WaitlistFacts{Path: "teams/team-test-a/channel_waitlist/imessage", ExpiresAt: now.Add(-time.Hour)}, rules.KeepForeign, ""},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			got, owner := rules.Waitlist(tc.facts, now)
			if got != tc.want || owner != tc.owner {
				t.Fatalf("Waitlist = %s for %q, want %s for %q", got, owner, tc.want, tc.owner)
			}
		})
	}
}

func TestBudget(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct{ limit, examine int }{
		"a limit of zero is refused":               {0, 10},
		"a limit above one page is refused":        {rules.MaxPage + 1, 10 * rules.MaxPage},
		"examining fewer than the limit is refuse": {100, 99},
	} {
		if _, err := rules.NewBudget(tc.limit, tc.examine); !errors.Is(err, rules.ErrBudget) {
			t.Errorf("%s: NewBudget(%d, %d) error = %v, want ErrBudget", name, tc.limit, tc.examine, err)
		}
	}
	budget, err := rules.NewBudget(100, 1000)
	if err != nil {
		t.Fatal(err)
	}
	cases := map[string]struct{ removed, examined, want int }{
		"the first page is the limit":                           {0, 0, 100},
		"a pass that removed everything it saw stops":           {100, 100, 0},
		"kept rows leave room: the next page is what remains":   {60, 100, 40},
		"a pass that kept everything reads another full page":   {0, 100, 100},
		"the examine budget caps the last page":                 {0, 950, 50},
		"the examine budget ends a pass that only keeps":        {0, 1000, 0},
		"removals at the limit stop even with budget remaining": {100, 400, 0},
	}
	for name, tc := range cases {
		if got := budget.Next(tc.removed, tc.examined); got != tc.want {
			t.Errorf("%s: Next(%d, %d) = %d, want %d", name, tc.removed, tc.examined, got, tc.want)
		}
	}
	if budget.Limit() != 100 || budget.Examine() != 1000 {
		t.Errorf("Limit, Examine = %d, %d", budget.Limit(), budget.Examine())
	}
}

func TestVerdictsListsEachVerdictOnce(t *testing.T) {
	t.Parallel()
	all := rules.Verdicts()
	sorted := slices.Clone(all)
	slices.Sort(sorted)
	if len(slices.Compact(sorted)) != len(all) || len(all) != 8 {
		t.Fatalf("Verdicts() = %v", all)
	}
}

func TestRetentionCannotWrapIntoTheFuture(t *testing.T) {
	t.Parallel()
	now := at(nowText)
	longest, err := rules.NewRetention(rules.MaxDays)
	if err != nil || !longest.Cutoff(now).Before(now) {
		t.Fatalf("maximum retention: %v, %v", longest, err)
	}
	if _, err := rules.NewRetention(rules.MaxDays + 1); err == nil {
		t.Fatal("accepted overflowing retention")
	}
}
