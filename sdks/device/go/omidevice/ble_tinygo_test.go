//go:build ble

package omidevice

import (
	"errors"
	"testing"

	"github.com/godbus/dbus/v5"
)

func TestGoneIsDisconnected(t *testing.T) {
	check := func(up bool, err error) (bool, error) {
		return goneIsDisconnected(func() (bool, error) { return up, err })()
	}

	gone := dbus.Error{Name: "org.freedesktop.DBus.Error.UnknownObject"}
	if up, err := check(false, gone); up || err != nil {
		t.Fatalf("removed device: want false, nil, got %v, %v", up, err)
	}
	noReply := errors.New("no reply")
	if _, err := check(false, noReply); !errors.Is(err, noReply) {
		t.Fatalf("other error: want it unchanged, got %v", err)
	}
	if up, err := check(true, nil); !up || err != nil {
		t.Fatalf("connected device: want true, nil, got %v, %v", up, err)
	}
}
