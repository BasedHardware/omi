package speakerstailstore

import (
	"strings"
	"testing"
)

func putBody() string {
	return strings.TrimSuffix(registration(), "}") + `,"generation":0,"operation":"put","manifest":"c70927ec189b242418d468f837f38091d118e294a145b3087c2d6b46b22ff9ae","leaves":[{"start":0,"count":1,"sha256":"0e86dd4ec81239d73af18cb057e30fe225d601aa903610fce71ca114c6b907ba","body":"b21pLnBlbmRhbnQub3B1czE2ay5tb25vLmxlYWYAAaqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqu7u7u7u7u7u7u7u7u7u7uwAAAAAAAAAAAQFAAAP4//4="}]}`
}

func TestPutCustody(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 10, registration(), "", 200, "replay")
	b.request(t, 11, strings.Replace(putBody(), "//4=", "//0=", 1), "", 422, "invalid")
	for range 2 {
		b.request(t, 11, putBody(), "", 200, `"state":"stored"`)
	}
	if b.svc.packs != 1 {
		t.Fatal("duplicate upload")
	}
	rows, err := b.Raw.Collection("pendant_journal_dispatch_dev").Documents(t.Context()).GetAll()
	if err != nil || len(rows) != 1 || rows[0].Data()["uid"] != b.uid {
		t.Fatal("dispatch", err)
	}
	work := b.read(t, "pendant_journal_dev/"+hash([]byte(b.uid))+"/pendant_journal_work/"+rows[0].Ref.ID)
	if work["state"] != "ready" {
		t.Fatal("missing obligation")
	}
}

func TestPutRevokedDuringStorage(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 10, registration(), "", 200, "replay")
	b.svc.onPack = func() { b.put(t, "account_deletions/"+b.uid, row{"wipe_status": "pending"}) }
	b.request(t, 11, putBody(), "", 409, "held")
	rows, err := b.Raw.Collection("pendant_journal_dispatch_dev").Documents(t.Context()).GetAll()
	if err != nil || len(rows) != 0 {
		t.Fatal("unexpected dispatch", err)
	}
}
