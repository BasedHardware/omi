package telemetrystore

import (
	"bytes"
	"encoding/csv"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
)

func TestClientActivityHeaders(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/device.csv")
	if err != nil {
		t.Fatal(err)
	}
	reader := csv.NewReader(bytes.NewReader(data))
	reader.FieldsPerRecord = 7
	rows, err := reader.ReadAll()
	if err != nil || len(rows) == 0 {
		t.Fatalf("device cases: %d rows, %v", len(rows), err)
	}
	for _, row := range rows {
		got, ok := ClientActivity(row[0], row[1], row[2])
		want := usernotifications.ClientActivity{OS: row[3], Platform: row[4], DeviceID: row[5], Version: row[6]}
		if got != want || ok != (want.OS != "") {
			t.Errorf("headers %q = %+v, %t, want %+v", row[:3], got, ok, want)
		}
	}
}
