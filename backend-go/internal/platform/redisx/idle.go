package redisx

import (
	"crypto/tls"
	"errors"
	"syscall"
	"time"
)

// alive reports whether a pooled connection can still take a command. An idle connection has
// nothing to read, so an end of stream, an error or unexpected bytes all mean it is spent.
// Python's client checks the same before it reuses one.
func (cn *conn) alive() bool {
	if cn.r.Buffered() > 0 {
		return false
	}
	nc := cn.nc
	if secure, ok := nc.(*tls.Conn); ok {
		nc = secure.NetConn()
	}
	socket, ok := nc.(syscall.Conn)
	if !ok {
		return true
	}
	// The last call's deadline has often passed, and would fail the read below.
	return nc.SetDeadline(time.Time{}) == nil && quiet(socket)
}

// quiet reads the socket once without waiting.
func quiet(socket syscall.Conn) bool {
	raw, err := socket.SyscallConn()
	if err != nil {
		return false
	}
	var readErr error
	err = raw.Read(func(fd uintptr) bool {
		var b [1]byte
		_, readErr = syscall.Read(int(fd), b[:])
		return true
	})
	return err == nil && (errors.Is(readErr, syscall.EAGAIN) || errors.Is(readErr, syscall.EINTR))
}
