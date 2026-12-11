package main

import (
	"fmt"
	"io"
)

// printer writes report lines and keeps the first write error, so a caller checks once.
type printer struct {
	w   io.Writer
	err error
}

func (p *printer) f(format string, args ...any) {
	if p.err == nil {
		_, p.err = fmt.Fprintf(p.w, format, args...)
	}
}
