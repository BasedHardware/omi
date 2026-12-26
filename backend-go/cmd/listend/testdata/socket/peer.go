package main

import (
	"bufio"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"testing"
)

func TestSocketPeer(t *testing.T) {
	input := bufio.NewScanner(os.Stdin)
	if !input.Scan() {
		t.Fatal("missing Python listen URL")
	}
	target, err := url.Parse(input.Text())
	if err != nil || target.Scheme != "ws" || target.Hostname() != "127.0.0.1" {
		t.Fatal("need loopback listen")
	}
	drain := make(chan struct{})
	s, _, err := newServer(config{upstream: *target}, drain)
	if err != nil {
		t.Fatal(err)
	}
	s.drainJitter = 0
	server := httptest.NewServer(http.HandlerFunc(s.listen))
	defer server.Close()
	fmt.Println("READY", server.URL)
	for input.Scan() {
		switch input.Text() {
		case "edge":
			s.percent = 100
		case "proxy":
			s.percent = 0
		case "drain":
			s.startDrain()
			close(drain)
		case "stop":
			return
		}
		s.sessions.Wait()
		fmt.Println("DONE")
	}
	if err := input.Err(); err != nil {
		t.Fatal(err)
	}
}
