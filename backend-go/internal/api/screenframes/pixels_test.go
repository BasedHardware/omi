package screenframes

import (
	"mime/multipart"
	"strings"
	"testing"
)

func TestWebPRejectedLikeOtherUnsupportedUploads(t *testing.T) {
	t.Parallel()
	for _, media := range []string{"image/webp", "IMAGE/WEBP", "image/gif"} {
		body := "--test\r\nContent-Disposition: form-data; name=\"file\"\r\nContent-Type: " + media + "\r\n\r\nRIFFxxxxWEBP\r\n--test--\r\n"
		data, err := uploadPart(multipart.NewReader(strings.NewReader(body), "test"))
		if data != nil || err == nil || err.Status != 415 || err.Reason != reasonImage || err.Detail != "frame_upload_requires_image" {
			t.Errorf("%s: %v, %v", media, data, err)
		}
	}
}
