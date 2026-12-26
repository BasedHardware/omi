package main

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestUnreceiptedSessions(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name         string
		err          error
		reason, mode string
	}{
		{"empty", nil, "", ""},
		{"ack_failed", nil, "", ""},
		{"debt_fenced", nil, "", ""},
		{"debt_fenced_later_audio", nil, "deletion_gate", "unknown"},
		{"prior_receipt", &pushdcustody.CommitError{Err: pushdcustody.ErrStorage, Regional: true, Stored: true}, "", ""},
		{"owner_fenced", docstore.ErrOwnerDeleting, "deletion_gate", "unknown"},
		{"deleted", &pushdcustody.CommitError{Err: pushdowner.ErrConversationDeleted}, "", ""},
		{"gate", pushdowner.ErrDestructiveOperation, "deletion_gate", "unknown"},
		{"ambiguous_post_write", &pushdcustody.CommitError{Err: pushdcustody.ErrDeleted}, "deletion_gate", "private"},
		{"regional", &pushdcustody.CommitError{Err: pushdcustody.ErrStorage, Regional: true}, "write_error", "regional"},
		{"overlap", &pushdcustody.CommitError{Err: pushd.ErrCustodyWindow, Regional: true, Overlap: true}, "overlap", "regional"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newCustodyFixture()
			f.writer.errs = []error{tc.err}
			m := newMetrics()
			c := f.session(m)
			if tc.name == "ack_failed" {
				c.ack = func(context.Context, pushd.Receipt) error { return errCustodyAck }
			}
			if tc.name == "debt_fenced" || tc.name == "debt_fenced_later_audio" {
				f.debt.err = docstore.ErrOwnerDeleting
			}
			if tc.name != "empty" {
				run := pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}
				if err := c.audio(t.Context(), run); err != nil {
					t.Fatal(err)
				}
				if tc.name == "deleted" || tc.name == "debt_fenced_later_audio" {
					if err := c.cut(t.Context()); err != nil {
						t.Fatal(err)
					}
					if err := c.audio(t.Context(), run); err != nil {
						t.Fatal(err)
					}
				}
			}
			checkUnreceipted(t, m, "", "")
			c.tail(t.Context())
			checkUnreceipted(t, m, tc.reason, tc.mode)
		})
	}
}

func TestUnreceiptedAfterEarlierWindow(t *testing.T) {
	t.Parallel()
	for _, first := range []error{nil, pushdowner.ErrConversationDeleted} {
		f := newCustodyFixture()
		f.writer.errs = []error{first, &pushdcustody.CommitError{Err: pushdcustody.ErrStorage, Regional: true}}
		m := newMetrics()
		c := f.session(m)
		if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
			t.Fatal(err)
		}
		if err := c.switchConversation(t.Context(), pushd.ConversationSwitch{From: "a", To: "b"}); err != nil {
			t.Fatal(err)
		}
		if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "b", PCM: seconds(1)}); err != nil {
			t.Fatal(err)
		}
		c.tail(t.Context())
		checkUnreceipted(t, m, "write_error", "regional")
	}
}

func checkUnreceipted(t *testing.T, m *metrics, reason, mode string) {
	t.Helper()
	families, err := m.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() != "omi_live_audio_unreceipted_sessions_total" {
			continue
		}
		if len(family.Metric) != 12 {
			t.Fatalf("series = %d", len(family.Metric))
		}
		var total float64
		for _, metric := range family.Metric {
			total += metric.GetCounter().GetValue()
		}
		if reason == "" && total == 0 {
			return
		}
		if reason != "" && total == 1 && value(m.unreceiptedSessions.WithLabelValues(reason, mode)) == 1 {
			return
		}
		t.Fatalf("unexpected series for %q/%q: %v", reason, mode, family.Metric)
	}
	t.Fatal("missing counter")
}
