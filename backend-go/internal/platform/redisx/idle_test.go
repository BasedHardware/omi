package redisx_test

import (
	"bufio"
	"net"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// A server, proxy or failover can close connections while they wait in the pool.
func TestDroppedIdleConnectionIsReplacedBeforeAWrite(t *testing.T) {
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := listener.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	commands, dropped := make(chan struct{}, 4), make(chan struct{}, 4)
	go func() {
		for {
			nc, acceptErr := listener.Accept()
			if acceptErr != nil {
				return
			}
			// One command per connection, then the server hangs up.
			if _, readErr := bufio.NewReader(nc).ReadString('Z'); readErr == nil {
				commands <- struct{}{}
				if _, writeErr := nc.Write([]byte(":1\r\n")); writeErr != nil {
					t.Error(writeErr)
				}
			}
			if closeErr := nc.Close(); closeErr != nil {
				t.Error(closeErr)
			}
			dropped <- struct{}{}
		}
	}()
	client, err := redisx.New(redisx.Config{Addr: listener.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, client)
	for range 3 {
		if _, doErr := client.Do(t.Context(), "SADD", "set", "Z"); doErr != nil {
			t.Fatalf("write on a dropped connection: %v", doErr)
		}
		select {
		case <-dropped:
		case <-time.After(5 * time.Second):
			t.Fatal("server kept the connection")
		}
		time.Sleep(20 * time.Millisecond) // the close reaches the client's socket
	}
	if len(commands) != 3 {
		t.Fatalf("server got %d commands, want 3", len(commands))
	}
}
