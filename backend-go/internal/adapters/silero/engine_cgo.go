//go:build cgo && silero

package silero

/*
#cgo LDFLAGS: -lonnxruntime
#include "bridge.h"
*/
import "C"

import (
	"errors"
	"unsafe"
)

type engine struct{ native *C.Silero }

func openEngine(data []byte) (*engine, error) {
	native := C.silero_open(unsafe.Pointer(&data[0]), C.size_t(len(data)))
	if native == nil {
		return nil, errors.New("open Silero ONNX session")
	}
	return &engine{native: native}, nil
}

func (e *engine) close() {
	if e.native != nil {
		C.silero_close(e.native)
		e.native = nil
	}
}

func (e *engine) run(input *[history + window]float32, state *[256]float32) (float32, error) {
	var probability C.float
	if C.silero_run(e.native, (*C.float)(&input[0]), (*C.float)(&state[0]), &probability) != 0 {
		return 0, errors.New("run Silero ONNX window")
	}
	return float32(probability), nil
}
