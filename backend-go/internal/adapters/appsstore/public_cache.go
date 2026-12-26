package appsstore

import (
	"bytes"
	"compress/zlib"
	"io"
	"strings"
)

// Python's database/apps_catalog_cache.py prefixes a zlib stream of compact JSON.
const publicCacheMagic = "omi-zlib-json:1:"

func encodePublicCache(raw []byte) ([]byte, error) {
	var out bytes.Buffer
	out.WriteString(publicCacheMagic)
	writer := zlib.NewWriter(&out)
	_, err := writer.Write(raw)
	closeErr := writer.Close()
	if err != nil {
		return nil, err
	}
	return out.Bytes(), closeErr
}

func decodePublicCache(raw string) (string, bool) {
	payload, compressed := strings.CutPrefix(raw, publicCacheMagic)
	if !compressed {
		// The new key also accepts plain JSON, as Python does.
		return raw, true
	}
	reader, err := zlib.NewReader(strings.NewReader(payload))
	if err != nil {
		return "", false
	}
	decoded, err := io.ReadAll(reader)
	closeErr := reader.Close()
	return string(decoded), err == nil && closeErr == nil
}
