package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func prepareDeveloperRows(secret string) devapistore.PrepareRows {
	codec := crypt.New(secret)
	return func(tx docstore.TenantReadTx, owner string, rows []developer.Document, at time.Time) error {
		clk := clock.Fixed{T: at}
		facts := rowfacts.New(tx, owner, codec, clk, nil, nil)
		facts.SuggestableVoices = voicefacts.New(tx, owner, codec, clk, nil)
		reveal := func(raw any, compressed bool) (any, error) {
			return storedcodec.RevealJSON(codec, owner, raw, compressed)
		}
		for i, fields := range rows {
			id, ok := fields["id"].(string)
			if !ok || fields["data_protection_level"] == "enhanced" && crypt.Check(secret) != nil {
				return devapistore.FullUnavailable()
			}
			transcript := storedcodec.Transcript(codec, owner, fields, devapistore.Parts(tx, id))
			stored := readmodel.Stored{ID: id, Fields: fields}
			row, present, err := rowprep.Prepare(stored, transcript, owner, codec, reveal, facts, at)
			if err != nil || !present || homeproject.CardHold(row, at) != nil {
				return devapistore.FullUnavailable()
			}
			rows[i] = row
		}
		return nil
	}
}
