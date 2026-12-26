package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"golang.org/x/time/rate"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestBrowserMatchesPython(t *testing.T) {
	var rows []struct {
		First     *string `json:"first"`
		Query     string  `json:"query"`
		Status    *string `json:"status"`
		Tombstone bool    `json:"tombstone"`
		Burst     bool    `json:"burst"`
		Watch     bool    `json:"watch"`
		Result    []any   `json:"result"`
	}
	data, err := os.ReadFile("testdata/browser.json")
	if err != nil || json.Unmarshal(data, &rows) != nil || len(rows) < 29 {
		t.Fatal("bad browser fixtures", err)
	}
	f := newReplayRig(t)
	l := f.localLive
	l.device = "web"
	f.wallTime.watch = make(chan time.Time, 1)
	marker := "account_deletions/" + l.binding.Owner
	tomb := f.user + "/deleted_conversations/" + l.binding.Conversation
	for i, row := range rows {
		t.Run(fmt.Sprint(i), func(t *testing.T) {
			if !row.Burst || !rows[i-1].Burst {
				l.budget = rate.NewLimiter(rate.Every(10*time.Second), 3)
			}
			if row.Status != nil {
				f.set(t, marker, map[string]any{"wipe_status": *row.Status})
			}
			if row.Tombstone {
				f.set(t, tomb, map[string]any{"deleted": true})
			}
			path := "/v4/web/listen?language=en&source=phone&client_conversation_id=" + l.binding.Conversation + "&" + row.Query
			c := dialRelay(t, f.url+path, nil)
			defer closeQuietly(c)
			if row.First != nil {
				if *row.First == "binary" {
					send(t, c, websocket.BinaryMessage, []byte("a"))
				} else {
					send(t, c, websocket.TextMessage, []byte(*row.First))
				}
			} else if row.Query != "" {
				if err := c.WriteJSON(map[string]string{"type": "auth", "token": bearer(f.header.Get("Authorization"))}); err != nil {
					t.Fatal(err)
				}
			}
			if c.SetReadDeadline(time.Now().Add(8*time.Second)) != nil {
				t.Fatal("deadline")
			}
			frames := []any{}
			for {
				var msg any
				err := c.ReadJSON(&msg)
				if err != nil {
					var end *websocket.CloseError
					if !errors.As(err, &end) {
						t.Fatal(err)
					}
					got := []any{frames, float64(end.Code), end.Text}
					a, ea := json.Marshal(got)
					b, eb := json.Marshal(row.Result)
					if ea != nil || eb != nil || !bytes.Equal(a, b) {
						t.Fatalf("got %v want %v", got, row.Result)
					}
					break
				}
				frames = append(frames, msg)
				if row.Watch {
					select {
					case p := <-f.mock:
						defer closeQuietly(p)
						readReplay(t, p, websocket.TextMessage)
						send(t, c, websocket.BinaryMessage, make([]byte, 3200))
						readReplay(t, p, websocket.BinaryMessage)
						f.set(t, marker, map[string]any{"wipe_status": "pending_deletion"})
						f.wallTime.watch <- f.wallTime.Now()
					case <-time.After(3 * time.Second):
						t.Fatal("missing provider")
					}
				}
			}
			f.sessions.Wait()
			if f.proxied.Load() != 0 || len(f.mock) != 0 || f.Exists(t, f.session) != row.Watch || f.read(t, f.conv)["transcript_segments"] != nil {
				t.Fatal("unexpected side effect")
			}
			for path, exists := range map[string]bool{marker: row.Status != nil, tomb: row.Tombstone} {
				if exists {
					if _, err := f.Raw.Doc(path).Delete(t.Context()); err != nil {
						t.Fatal(err)
					}
				}
			}
		})
	}
}

func TestBootstrapMatchesPython(t *testing.T) {
	var rows []struct {
		Plan     string        `json:"plan"`
		Seconds  int64         `json:"seconds"`
		Single   bool          `json:"single"`
		Language string        `json:"language"`
		Selected string        `json:"selected"`
		Managed  bool          `json:"managed"`
		Warning  bool          `json:"warning"`
		Options  launchOptions `json:"options"`
	}
	data, err := os.ReadFile("testdata/bootstrap.json")
	if err != nil || json.Unmarshal(data, &rows) != nil || len(rows) != 42 {
		t.Fatal("bad launch traces", err)
	}
	f := newReplayRig(t)
	l := f.localLive
	writer, err := listenlive.OpenReplay(t.Context(), l.store, l.binding, l.secret, f.wall, *f.policy.policy.SonioxReplay, f.policy.current)
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(writer)
	now := f.wall.Now().UTC()
	for _, row := range rows {
		row.Options.seed(t, f, row.Plan, row.Single, now)
		for h, n := range []int64{row.Seconds / 2, row.Seconds - row.Seconds/2} {
			id := fmt.Sprintf("%s-01-%02d", now.Format("2006-01"), h)
			f.set(t, f.user+"/hourly_usage/"+id, map[string]any{"id": id, "year": now.Year(), "month": int(now.Month()), "transcription_seconds": n})
		}
		selected, managed, err := writer.Bootstrap(t.Context(), row.Language, false)
		if row.Options.Deleting {
			if !errors.Is(err, docstore.ErrOwnerDeleting) {
				t.Fatal(err)
			}
			if _, ok := f.read(t, f.user)["subscription"]; ok {
				t.Fatal("unexpected subscription")
			}
			continue
		}
		if row.Options.Created != nil {
			sameTrace(t, f.read(t, f.user)["subscription"], row.Options.Created)
		}
		if err != nil || selected != row.Selected || managed != row.Managed || writer.PlusWarning() != row.Warning {
			t.Errorf("%+v got %s %v %v", row, selected, managed, err)
		}
	}
}

type launchOptions struct {
	Omit     string         `json:"omit"`
	Created  map[string]any `json:"created"`
	Deleting bool           `json:"deleting"`
	Status   string         `json:"status"`
	End      *int64         `json:"end"`
	Promo    map[string]any `json:"promo"`
	Grants   [][3]int64     `json:"grants"`
	Prior    int64          `json:"prior"`
}

func (o launchOptions) seed(t *testing.T, f *replayRig, plan string, single bool, now time.Time) {
	t.Helper()
	sub := map[string]any{"plan": plan, "status": "active", "current_period_end": 2000000000}
	if o.Status != "" {
		sub["status"] = o.Status
	}
	if o.End != nil {
		sub["current_period_end"] = *o.End
	}
	user := map[string]any{"uid": f.localLive.binding.Owner, "subscription": sub, "transcription_preferences": map[string]any{"single_language_mode": single}}
	if o.Deleting {
		f.set(t, "account_deletions/"+f.localLive.binding.Owner, map[string]any{"wipe_status": "pending_deletion"})
	}
	switch o.Omit {
	case "both":
		delete(user, "subscription")
		delete(user, "transcription_preferences")
	case "empty_vocabulary":
		user["transcription_preferences"] = map[string]any{"vocabulary": []string{}}
	case "subscription", "transcription_preferences":
		delete(user, o.Omit)
	}
	if o.Promo != nil {
		user["subscription_promo"] = o.Promo
	}
	if len(o.Grants) != 0 {
		start := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
		grants := map[string]any{}
		for i, v := range o.Grants {
			grants[fmt.Sprint(i)] = map[string]any{"seconds": v[0], "granted_at": start.Unix() + v[1], "expires_at": start.Unix() + 40*86400, "baseline_seconds": v[2], "allowance_seconds": 18000}
		}
		user["support_transcription_credit"] = grants
		prev := start.AddDate(0, -1, 0)
		id := prev.Format("2006-01") + "-01-00"
		f.set(t, f.user+"/hourly_usage/"+id, map[string]any{"id": id, "year": prev.Year(), "month": int(prev.Month()), "transcription_seconds": o.Prior})
	}
	f.set(t, f.user, user)
}
