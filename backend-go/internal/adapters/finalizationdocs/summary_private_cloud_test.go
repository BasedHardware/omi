package finalizationdocs

import "testing"

func TestPrivateCloudMissingIsEnabled(t *testing.T) {
	t.Parallel()
	row := document{"record_lane_owner": "batch_live_v1"}
	if privateCloudFenceDenies(row, document{}) {
		t.Fatal("missing conversation flag denied")
	}
	row["private_cloud_sync_enabled"] = true
	if privateCloudFenceDenies(row, document{}) {
		t.Fatal("explicit true denied")
	}
}

func TestPrivateCloudExplicitFalseSkips(t *testing.T) {
	t.Parallel()
	row := document{"record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": false}
	if !privateCloudFenceDenies(row, document{}) {
		t.Fatal("explicit conversation false admitted")
	}
	missing := document{"record_lane_owner": "batch_live_v1"}
	if !privateCloudFenceDenies(missing, document{"private_cloud_sync_enabled": false}) {
		t.Fatal("explicit user false admitted")
	}
	custom := document{"record_lane_owner": "batch_live_v1", "uses_custom_stt": true, "private_cloud_sync_enabled": true}
	if !privateCloudFenceDenies(custom, document{}) {
		t.Fatal("custom STT admitted")
	}
	if privateCloudFenceDenies(document{"private_cloud_sync_enabled": false}, document{}) {
		t.Fatal("non-batch lane denied")
	}
}

func TestStrandedMissingFlagBackfill(t *testing.T) {
	t.Parallel()
	// The scan tick is RepairSummary. The fence predicate is what used to skip
	// the row; once it allows a missing flag, the existing scan admits it.
	row := document{"record_lane_owner": "batch_live_v1"}
	if privateCloudFenceDenies(row, document{}) {
		t.Fatal("stranded missing flag still denied")
	}
	if !privateCloudFenceDenies(document{"record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": false}, document{}) {
		t.Fatal("explicit false would be backfilled")
	}
}
