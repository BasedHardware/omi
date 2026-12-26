package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"golang.org/x/time/rate"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestHeaderMatchesPython(t *testing.T) {
	var rows struct {
		Path  string `json:"path"`
		Cases []struct {
			User   string `json:"user"`
			Query  string `json:"query"`
			Result []any  `json:"result"`
		} `json:"cases"`
	}
	data, err := os.ReadFile("testdata/header.json")
	if err != nil || json.Unmarshal(data, &rows) != nil || len(rows.Cases) != 20 {
		t.Fatal("missing header fixtures", err)
	}
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	f := browserRig(t, h.Store, "en")
	l := f.localLive
	l.device = "ios_abcde012"
	for i, row := range rows.Cases {
		t.Run(fmt.Sprint(i, row.User), func(t *testing.T) {
			if row.User != "burst" || rows.Cases[i-1].User != "burst" {
				l.budget = rate.NewLimiter(rate.Every(10*time.Second), 3)
			}
			header := f.header.Clone()
			switch row.User {
			case "":
				header.Del("Authorization")
			case "malformed":
				header.Set("Authorization", "bad")
			case "deleted", "tombstone":
				path, fields := "account_deletions/"+l.binding.Owner, map[string]any{"wipe_status": "pending_deletion"}
				if row.User == "tombstone" {
					path, fields = f.user+"/deleted_conversations/"+l.binding.Conversation, map[string]any{"deleted": true}
				}
				f.set(t, path, fields)
				defer func() {
					if _, e := f.Raw.Doc(path).Delete(t.Context()); e != nil {
						t.Fatal(e)
					}
				}()
			}
			sameTrace(t, observeHeader(t, f.url+rows.Path+row.Query, header), row.Result)
			f.sessions.Wait()
			if f.proxied.Load() != 0 || len(f.mock) != 0 || f.Exists(t, f.conv) || f.Exists(t, f.session) {
				t.Fatal("unexpected header admission side effect")
			}
		})
	}
}

func observeHeader(t *testing.T, url string, header http.Header) []any {
	t.Helper()
	d := websocket.Dialer{HandshakeTimeout: 3 * time.Second}
	c, resp, err := d.DialContext(t.Context(), wsURL(url), header)
	if resp != nil {
		defer closeQuietly(resp.Body)
	}
	if err != nil {
		if resp == nil {
			t.Fatal(err)
		}
		return []any{resp.StatusCode}
	}
	defer closeQuietly(c)
	if err = c.SetReadDeadline(time.Now().Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	frames := []any{}
	for {
		var msg any
		if err = c.ReadJSON(&msg); err != nil {
			var end *websocket.CloseError
			if !errors.As(err, &end) {
				t.Fatal(err)
			}
			return []any{frames, end.Code, end.Text}
		}
		frames = append(frames, msg)
	}
}
