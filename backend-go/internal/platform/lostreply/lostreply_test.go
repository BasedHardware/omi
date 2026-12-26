package lostreply

import (
	"bufio"
	"net"
	"testing"
)

func TestTheStoreActsAndOnlyTheMatchingReplyIsLost(t *testing.T) {
	var config net.ListenConfig
	store, err := config.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	applied := make(chan string, 4)
	go func() {
		for {
			conn, err := store.Accept()
			if err != nil {
				return
			}
			go func() {
				for lines := bufio.NewScanner(conn); lines.Scan(); {
					applied <- lines.Text()
					if _, err := conn.Write([]byte("ok\n")); err != nil {
						return
					}
				}
			}()
		}
	}()
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	addr, lost := Proxy(t, store.Addr().String(), "claim")
	call := func(request string) (answered bool) {
		t.Helper()
		var dialer net.Dialer
		conn, err := dialer.DialContext(t.Context(), "tcp", addr)
		if err != nil {
			t.Fatal(err)
		}
		defer drop(conn)
		if _, err = conn.Write([]byte(request + "\n")); err != nil {
			t.Fatal(err)
		}
		_, err = bufio.NewReader(conn).ReadString('\n')
		if got := <-applied; got != request {
			t.Fatalf("the store got %q, want %q", got, request)
		}
		return err == nil
	}
	for i, want := range []bool{true, false, true} {
		if answered := call([]string{"read", "claim", "claim again"}[i]); answered != want {
			t.Fatalf("call %d answered %t, want %t", i, answered, want)
		}
	}
	if lost() != 1 {
		t.Fatalf("%d lost replies", lost())
	}
}
