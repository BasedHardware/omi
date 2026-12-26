package main

import (
	"bytes"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"testing"

	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/option"
)

func TestChatDataUnselected(t *testing.T) {
	unit, err := (&batch{}).chatData()
	if err != nil {
		t.Fatal(err)
	}
	err = filepath.WalkDir("../../deploy/apid", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		if bytes.Contains(data, []byte(unit.Name)) {
			t.Errorf("%s selects %s", path, unit.Name)
		}
		for _, r := range unit.Routes {
			if bytes.Contains(data, []byte(r.Method+" "+r.Pattern+"\n")) {
				t.Errorf("%s contains %s", path, r.Pattern)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestSignChatThumbnail(t *testing.T) {
	const email = "signer@example.test"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/v1/projects/-/serviceAccounts/"+email+":signBlob" {
			t.Errorf("unexpected IAM request %s %s", r.Method, r.URL.Path)
		}
		if _, err := w.Write([]byte(`{"signedBlob":"AQID"}`)); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	iam, err := iamcredentials.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(server.URL+"/"))
	if err != nil {
		t.Fatal(err)
	}
	raw, err := signChatThumbnail(t.Context(), iam, email, "chat-files", "owner/photo 1.jpg")
	if err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(raw)
	if err != nil {
		t.Fatal(err)
	}
	if u.Host != "storage.googleapis.com" || u.EscapedPath() != "/chat-files/owner/photo%201.jpg" || u.Query().Get("X-Goog-Expires") != "518400" || u.Query().Get("X-Goog-Signature") != "010203" {
		t.Errorf("unexpected signed URL %s", raw)
	}
}
