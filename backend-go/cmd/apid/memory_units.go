package main

import (
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userdatawritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) memoryPages() memorystore.History {
	ttl, err := strconv.Atoi(strings.TrimSpace(os.Getenv("MEMORY_V3_CURSOR_TTL_SECONDS")))
	if err != nil {
		ttl = 86400
	}
	archive := true
	switch strings.ToLower(strings.TrimSpace(os.Getenv("MEMORY_UNDECIDED_VISIBLE"))) {
	case "0", "false", "off", "no":
		archive = false
	}
	budget := listReadBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT"))
	if override, err := strconv.ParseFloat(strings.TrimSpace(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS")), 64); err == nil && override > 24 {
		budget = time.Duration(override * float64(time.Second))
	}
	return memorystore.History{
		ReadBudget: budget, MaxDocuments: listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS")),
		Docs: b.docs, Clock: clock.System{}, ReviewArchive: archive,
		Cursors: memorystore.MCPCursors{Key: os.Getenv("MEMORY_V3_CURSOR_SECRET"), TTL: time.Duration(max(ttl, 1)) * time.Second},
	}
}

func (b *batch) memoryHistory() (apix.Unit, error) {
	return memories.HistoryUnit(b.memoryPages()), nil
}

func (b *batch) memoryImports() (apix.Unit, error) {
	full := strings.EqualFold(strings.TrimSpace(os.Getenv("MEMORY_IMPORT_BODY_STORAGE_MODE")), "full")
	store := userdatawritestore.Store{Docs: b.docs, Clock: clock.System{}, StoreFullBody: full}
	if b.metrics != nil {
		var err error
		store.ImportMetrics, err = userdatawritestore.NewImportMetrics(b.metrics)
		if err != nil {
			return apix.Unit{}, err
		}
	}
	return userdatawrite.ImportUnit(store), nil
}

func (b *batch) memoryProduct() (*memorystore.Product, error) {
	if b.docs == nil {
		return &memorystore.Product{}, nil
	}
	secret := os.Getenv("ENCRYPTION_SECRET")
	if err := crypt.Check(secret); err != nil {
		return nil, err
	}
	if b.memoryReader != nil {
		return b.memoryReader, nil
	}
	product := memorystore.NewProduct(b.memoryPages(), crypt.New(secret), os.Getenv("OMI_MEMORY_READ_RETRY_BURST"), os.Getenv("FIRESTORE_READ_LEVERS"))
	if n, err := strconv.Atoi(strings.TrimSpace(os.Getenv("OMI_MEMORY_SEARCH_MAX_SCAN_ROWS"))); err == nil && n > 0 {
		product.SearchScanRows = n
	}
	b.memoryReader = product
	return product, nil
}

func (b *batch) memoryList() (apix.Unit, error) {
	product, err := b.memoryProduct()
	if err != nil {
		return apix.Unit{}, err
	}
	return memories.ListUnit(product), nil
}

func (b *batch) memorySearch() (apix.Unit, error) {
	product, err := b.memoryProduct()
	if err != nil {
		return apix.Unit{}, err
	}
	return memories.SearchUnit(product), nil
}

func (b *batch) memoryQueue() (apix.Unit, error) {
	return memories.QueueUnit(memorystore.Queue{Docs: b.docs, Clock: clock.System{}}), nil
}
