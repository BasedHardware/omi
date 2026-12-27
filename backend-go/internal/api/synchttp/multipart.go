package synchttp

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"math"
	"mime"
	"mime/multipart"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type clip struct {
	File
	data     []byte
	original string
}

func digest(data []byte) string { return fmt.Sprintf("%x", sha256.Sum256(data)) }

func multipartError(shared bool, code, message string) output {
	if shared {
		return detail(400, message)
	}
	return coded(400, code, "Invalid sync multipart upload")
}

func parts(in apix.Input, shared bool) ([]clip, output) {
	files, o := parseParts(in, shared)
	if !shared || (o.Status != 0 && o.Status != 422) {
		return files, o
	}
	var validation model
	if len(in.Query("conversation_id")) == 0 {
		validation.problem([]any{"query", "conversation_id"}, "missing", "Field required", nil, nil)
	}
	const header = "X-Omi-Shared-Receipt"
	if len(in.HeaderValues(header)) == 0 {
		validation.problem([]any{"header", header}, "missing", "Field required", nil, nil)
	} else if descriptor := in.Header(header); utf8.RuneCountInString(descriptor) > 1024 {
		validation.problem([]any{"header", header}, "string_too_long", "String should have at most 1024 characters", descriptor, fields{"max_length": 1024})
	}
	// Both expand_upload and sync_local_files_v2 validate the same files.
	if o.Status == 422 {
		body, ok := o.Body.(fields)
		if !ok {
			return nil, o
		}
		issues, ok := body["detail"].([]fields)
		if !ok {
			return nil, o
		}
		validation.issues = append(validation.issues, issues...)
		validation.issues = append(validation.issues, issues...)
	}
	return files, validation.result()
}

func parseParts(in apix.Input, shared bool) ([]clip, output) {
	media, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if !strings.HasPrefix(strings.ToLower(in.Header("Content-Type")), "multipart/form-data") {
		return nil, missing("body", "files")
	}
	if err != nil || media != "multipart/form-data" || params["boundary"] == "" {
		return nil, multipartError(shared, "malformed_multipart", "Missing boundary in multipart.")
	}
	src, size := in.Upload, in.Length
	if src == nil {
		src, size = bytes.NewReader(in.Body), int64(len(in.Body))
	}
	if size < 0 {
		size = maxPart
	}
	var names []string
	files, o := readParts(multipart.NewReader(src, params["boundary"]), shared, make([]byte, min(size, maxPart)+1), &names)
	if o.Status == 0 && in.Uploaded != nil {
		in.Uploaded(names)
	}
	return files, o
}

func readParts(reader *multipart.Reader, shared bool, scratch []byte, names *[]string) ([]clip, output) {
	var files []clip
	var validation model
	counts := map[string]int{}
	for {
		part, e := reader.NextRawPart()
		if errors.Is(e, io.EOF) && errors.Unwrap(e) == nil {
			break
		}
		if e != nil {
			return nil, multipartError(shared, "malformed_multipart", "Malformed multipart body")
		}
		_, params, e := mime.ParseMediaType(part.Header.Get("Content-Disposition"))
		name, named := params["name"]
		if !validDisposition(e, named) {
			return nil, multipartError(shared, "malformed_multipart", `The Content-Disposition header field "name" must be provided.`)
		}
		filename, isFile := params["filename"]
		if o := countPart(counts, names, filename, isFile, shared); o.Status != 0 {
			return nil, o
		}
		n, o := readPart(part, scratch, shared)
		if o.Status != 0 {
			return nil, o
		}
		if name != "files" {
			continue
		}
		data := scratch[:n:n]
		scratch = scratch[n:]
		const message = "Value error, Expected UploadFile, received: <class 'str'>"
		switch {
		case isFile:
			files = append(files, clip{Name: filename, original: filename, data: data})
		case shared:
			validation.problem([]any{"body", "files", len(files) + len(validation.issues)}, "value_error", message, string(data), fields{"error": fields{}})
		default:
			return nil, invalid("body", "files", "value_error", message, string(data))
		}
	}
	if len(validation.issues) > 0 {
		return nil, validation.result()
	}
	if len(files) == 0 {
		return nil, missing("body", "files")
	}
	return files, output{}
}

func readPart(part *multipart.Part, scratch []byte, shared bool) (int, output) {
	// Read straight into a single bounded arena. No body copy or growing
	// ReadAll buffers. One spare byte distinguishes a full part from overflow.
	n, e := io.ReadFull(part, scratch)
	if e != nil && !errors.Is(e, io.ErrUnexpectedEOF) && !errors.Is(e, io.EOF) {
		return 0, multipartError(shared, "malformed_multipart", "Malformed multipart body")
	}
	if n == len(scratch) {
		return 0, multipartError(shared, "too_large", "Part exceeded maximum size of 204800KB.")
	}
	return n, output{}
}

// countPart also keeps every file name, whatever its field, as Python's form does.
func countPart(counts map[string]int, names *[]string, filename string, isFile, shared bool) output {
	kind := "fields"
	if isFile {
		kind = "files"
		*names = append(*names, filename)
	}
	counts[kind]++
	if counts[kind] > 1000 {
		return multipartError(shared, "too_many_parts", "Too many "+kind+". Maximum number of "+kind+" is 1000.")
	}
	return output{}
}

func (p Ports) expand(ctx context.Context, c apix.Call, in apix.Input, files []clip, recoverFile func(context.Context, apix.Call, Sparse, []byte) ([]byte, error)) output {
	descriptor := in.Header("X-Omi-Shared-Receipt")
	if o := coverageLimit(ctx, c, p.Cache); o.Status != 0 {
		return o
	}
	miss := detail(409, "Capture receipt unavailable")
	miss.Header = headers{"X-Omi-Shared-Receipt": "miss"}
	q, o := receiptFields([]byte(descriptor))
	if o.Status != 0 || !matches(`^[a-zA-Z0-9_.-]{1,255}$`, q.Name) || !matches(`^[0-9a-f]{64}$`, q.SHA256) || len(files) != 1 || files[0].Name != q.Name || q.Conversation != query(in, "conversation_id") {
		return miss
	}
	data, err := recoverFile(ctx, c, q, files[0].data)
	if errors.Is(err, ErrPrivacyBlocked) {
		return detail(403, "Capture unavailable")
	}
	if err != nil || len(data) > 8<<20 || digest(data) != q.SHA256 {
		return miss
	}
	files[0].data = data
	return output{}
}

func matches(expr, s string) bool { return regexp.MustCompile(expr).MatchString(s) }

var collisionSequence = regexp.MustCompile(`^(.+?)(_clke[0-9a-z]{1,32})?_([0-9]+(?:\.[0-9]+)?)_(u[0-9]{1,9})\.bin$`)

func canonicalName(name string) string {
	return collisionSequence.ReplaceAllString(name, "${1}_${4}${2}_${3}.bin")
}

// A receipt probe carries the phone's names. Match POST's spelling without
// merging two members of a bundle or changing any signed retry claims.
func (p Ports) receiptIdentity(uid string, files []Claim) string {
	normalized := make([]Claim, len(files))
	seen := make(map[string]bool, len(files))
	for i, f := range files {
		f.Name = canonicalName(f.Name)
		if seen[f.Name] {
			return p.identity(uid, files)
		}
		seen[f.Name] = true
		normalized[i] = f
	}
	return p.identity(uid, normalized)
}

func canonical(files []clip) []clip {
	kept := files[:0]
	old, names := map[string]bool{}, map[string]bool{}
	for _, f := range files {
		if len(f.data) <= 4 {
			continue
		}
		old[f.Name] = true
		f.Name = canonicalName(f.Name)
		names[f.Name] = true
		kept = append(kept, f)
	}
	if len(old) != len(names) {
		for i := range kept {
			kept[i].Name = kept[i].original
		}
	}
	return kept
}

func timestamp(name string) (float64, bool) {
	raw := name[strings.LastIndexByte(name, '_')+1:]
	if i := strings.LastIndexByte(raw, '.'); i >= 0 {
		raw = raw[:i]
	}
	raw = strings.TrimSpace(raw)
	if !matches(`^[+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$`, raw) {
		return 0, false
	}
	stamp, err := strconv.ParseFloat(raw, 64)
	if stamp > 1e10 {
		stamp /= 1000
	}
	return stamp, err == nil && stamp > 0 && stamp < 253402300800
}

func offsets(in apix.Input, b *Batch) output {
	for i, key := range []string{"audio_start_seconds", "audio_end_seconds"} {
		if len(in.Query(key)) == 0 {
			continue
		}
		raw := query(in, key)
		v, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
		if err != nil || math.IsInf(v, 0) || math.IsNaN(v) {
			return invalid("query", key, "float_parsing", "Input should be a valid number, unable to parse string as a number", raw)
		}
		if i == 0 {
			b.Start = &v
		} else {
			b.End = &v
		}
	}
	return output{}
}

func validDisposition(err error, named bool) bool { return err == nil && named }
