package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"time"
)

// A private listener for the co-located record admission process. Only the
// holder of a sealed, compute-authorized unit has access to this socket.
// No public route, client credentials, storage URLs or caller-selected hosts.
func serveFinish(ctx context.Context, path, upstream string) error {
	u, err := url.Parse(upstream)
	dir, statErr := os.Stat(filepath.Dir(path))
	if err != nil || u.Host == "" || (u.Scheme != "http" && u.Scheme != "https") || u.User != nil ||
		u.RawQuery != "" || u.Fragment != "" || !filepath.IsAbs(path) || statErr != nil || dir.Mode().Perm()&0077 != 0 {
		return errors.New("finish requires private socket directory and fixed GPU URL")
	}
	listener, err := net.Listen("unix", path)
	if err != nil {
		return errors.New("cannot open finish socket")
	}
	defer listener.Close()
	client := &http.Client{Timeout: 15 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	server := &http.Server{Handler: finishHandler(client, u.JoinPath("v2/transcribe").String()), ReadTimeout: 5 * time.Second, WriteTimeout: 22 * time.Second, IdleTimeout: 20 * time.Second}
	stop := context.AfterFunc(ctx, func() { _ = server.Close() })
	defer stop()
	if err := server.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
		return errors.New("finish listener failed")
	}
	return nil
}

func finishHandler(client *http.Client, endpoint string) http.Handler {
	slots := make(chan struct{}, 4)
	mux := http.NewServeMux()
	mux.HandleFunc("POST /finish", func(w http.ResponseWriter, r *http.Request) {
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		const limit = 300*32000 + 44
		if r.ContentLength < 45 || r.ContentLength > limit {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		var body bytes.Buffer
		form := multipart.NewWriter(&body)
		part, err := form.CreateFormFile("file", "audio.wav")
		if err != nil {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		n, err := io.Copy(part, io.LimitReader(r.Body, limit+1))
		if err != nil || n != r.ContentLength || form.Close() != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		req, err := http.NewRequestWithContext(r.Context(), http.MethodPost, endpoint, &body)
		if err != nil {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		req.Header.Set("Content-Type", form.FormDataContentType())
		req.Header.Set("X-Omi-STT-Surface", "finish")
		response, err := client.Do(req)
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		defer response.Body.Close()
		if response.StatusCode != http.StatusOK {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		const maxResult = 2 << 20
		data, err := io.ReadAll(io.LimitReader(response.Body, maxResult+1))
		if err != nil || len(data) > maxResult {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "no-store")
		_, _ = w.Write(data)
	})
	return mux
}
