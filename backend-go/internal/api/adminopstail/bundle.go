package adminopstail

import (
	"bytes"
	"encoding/binary"
	"errors"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Python detects byte order before json.loads. Decode only for validation:
// the storage port must receive the original bytes, including any BOM.
func bundleText(data []byte) []rune {
	var order binary.ByteOrder
	switch {
	case bytes.HasPrefix(data, []byte{0xfe, 0xff}):
		order, data = binary.BigEndian, data[2:]
	case bytes.HasPrefix(data, []byte{0xff, 0xfe}):
		order, data = binary.LittleEndian, data[2:]
	case len(data) >= 2 && data[0] == 0:
		order = binary.BigEndian
	case len(data) >= 2 && data[1] == 0:
		order = binary.LittleEndian
	default:
		if !utf8.Valid(data) {
			return nil
		}
		return []rune(string(bytes.TrimPrefix(data, []byte("\xef\xbb\xbf"))))
	}
	if len(data)%2 != 0 {
		return nil
	}
	units := make([]uint16, len(data)/2)
	for i := range units {
		units[i] = order.Uint16(data[2*i:])
	}
	return utf16.Decode(units)
}

func validateBundle(data []byte) *apix.Error {
	version, err := apix.PythonJSONNumber(bundleText(data), "schema_version")
	if errors.Is(err, apix.ErrPythonJSONLimit) {
		return errBundleInternal
	}
	if err != nil {
		return fault(400, "Diagnostics bundle must be JSON")
	}
	if version != 2 && version != 3 {
		return fault(400, "Unsupported diagnostics schema")
	}
	return nil
}
