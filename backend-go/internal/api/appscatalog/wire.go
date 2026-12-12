package appscatalog

import (
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ageHeader reports how old the catalog snapshot behind a response is, in whole seconds.
const ageHeader = "X-Omi-Catalog-Age"

// pyFloat is a float the wire writes as Python does: always a float literal.
type pyFloat float64

// MarshalJSON writes the float as Python's json module does.
func (f pyFloat) MarshalJSON() ([]byte, error) { return []byte(rules.FloatJSON(float64(f))), nil }

func float(f *float64) *pyFloat {
	if f == nil {
		return nil
	}
	out := pyFloat(*f)
	return &out
}

// optionWire is AppSelectOption.
type optionWire struct {
	Title string `json:"title"`
	ID    string `json:"id"`
}

func option(o rules.Option) optionWire { return optionWire{Title: o.Title, ID: o.ID} }

func optionRef(o *rules.Option) *optionWire {
	if o == nil {
		return nil
	}
	wire := option(*o)
	return &wire
}

func options(list []rules.Option) []optionWire {
	out := make([]optionWire, 0, len(list))
	for _, o := range list {
		out = append(out, option(o))
	}
	return out
}

// capabilityWire is AppCapabilityResponse.
type capabilityWire struct {
	Title    string       `json:"title"`
	ID       string       `json:"id"`
	Triggers []optionWire `json:"triggers"`
	Actions  []actionWire `json:"actions"`
	Scopes   []optionWire `json:"scopes"`
}

type actionWire struct {
	Title       string  `json:"title"`
	ID          string  `json:"id"`
	DocURL      *string `json:"doc_url"`
	Description *string `json:"description"`
}

// pageWire is AppPagination.
type pageWire struct {
	Total       int        `json:"total"`
	Count       int        `json:"count"`
	Offset      int        `json:"offset"`
	Limit       int        `json:"limit"`
	HasNext     bool       `json:"hasNext"`
	HasPrevious bool       `json:"hasPrevious"`
	Links       *linksWire `json:"links"`
}

type linksWire struct {
	Next     *string `json:"next"`
	Previous *string `json:"previous"`
}

func page(p *rules.Page) *pageWire {
	if p == nil {
		return nil
	}
	wire := &pageWire{
		Total: p.Total, Count: p.Count, Offset: p.Offset, Limit: p.Limit, HasNext: p.HasNext, HasPrevious: p.HasPrevious,
	}
	if p.Links != nil {
		wire.Links = &linksWire{Next: p.Links.Next, Previous: p.Links.Previous}
	}
	return wire
}

// catalogWire is AppCatalogResponse.
type catalogWire struct {
	Data       []itemWire  `json:"data"`
	Pagination *pageWire   `json:"pagination"`
	Capability *optionWire `json:"capability"`
	Category   *optionWire `json:"category"`
	Groups     []groupWire `json:"groups"`
	Meta       *metaWire   `json:"meta"`
}

// groupWire is AppCatalogGroup.
type groupWire struct {
	Capability *optionWire `json:"capability"`
	Category   *optionWire `json:"category"`
	Data       []itemWire  `json:"data"`
	Pagination *pageWire   `json:"pagination"`
	Count      *int        `json:"count"`
}

// metaWire is AppCatalogMeta.
type metaWire struct {
	Capabilities []optionWire `json:"capabilities"`
	GroupCount   int          `json:"groupCount"`
	Limit        *int         `json:"limit"`
	Offset       *int         `json:"offset"`
	TotalApps    *int         `json:"totalApps"`
}

// searchWire is AppSearchResponse.
type searchWire struct {
	Data       []itemWire  `json:"data"`
	Pagination pageWire    `json:"pagination"`
	Filters    filtersWire `json:"filters"`
}

// filtersWire is AppSearchFilters: the request's parameters echoed back.
type filtersWire struct {
	Query         *string  `json:"query"`
	Category      *string  `json:"category"`
	Rating        *pyFloat `json:"rating"`
	Capability    *string  `json:"capability"`
	Sort          string   `json:"sort"`
	MyApps        *bool    `json:"my_apps"`
	InstalledApps *bool    `json:"installed_apps"`
}

type testerWire struct {
	IsTester bool `json:"is_tester"`
}

func aged(body any, age int64) apix.Output {
	return apix.Output{Body: body, Header: map[string]string{ageHeader: strconv.FormatInt(age, 10)}}
}

func encodeList(list appList) apix.Output {
	out := make([]baseWire, 0, len(list.views))
	for _, v := range list.views {
		wire := base(v)
		if list.hideLinks && wire.PaymentLink != nil && *wire.PaymentLink != "" {
			wire.PaymentLink = nil
		}
		out = append(out, wire)
	}
	return aged(out, int64(list.age.Seconds()))
}

func encodeCatalog(p catalogPage) apix.Output {
	wire := catalogWire{
		Data: catalogItems(p.data), Pagination: page(p.page), Capability: optionRef(p.capability),
		Category: optionRef(p.category), Groups: make([]groupWire, 0, len(p.groups)),
	}
	for _, group := range p.groups {
		wire.Groups = append(wire.Groups, groupWire{
			Capability: optionRef(group.capability), Category: optionRef(group.category),
			Data: catalogItems(group.data), Pagination: page(group.page), Count: group.count,
		})
	}
	if p.meta != nil {
		wire.Meta = &metaWire{
			Capabilities: options(p.meta.capabilities), GroupCount: p.meta.groupCount, Limit: p.meta.limit,
			Offset: p.meta.offset, TotalApps: p.meta.totalApps,
		}
	}
	return aged(wire, int64(p.age.Seconds()))
}

func encodeSearch(p searchPage) apix.Output {
	sort := text(p.request.sort)
	if sort == "" {
		sort = "name"
	}
	return apix.Output{Body: searchWire{
		Data: catalogItems(p.data), Pagination: *page(&p.page),
		Filters: filtersWire{
			Query: p.request.query, Category: p.request.category, Rating: float(p.request.rating),
			Capability: p.request.capability, Sort: sort, MyApps: p.request.mine, InstalledApps: p.request.installed,
		},
	}}
}

func encodeIDs(ids []string) apix.Output {
	if ids == nil {
		ids = []string{}
	}
	return apix.Output{Body: ids}
}

func encodeOptions(list []rules.Option) apix.Output { return apix.Output{Body: options(list)} }

func encodeTester(is bool) apix.Output { return apix.Output{Body: testerWire{IsTester: is}} }

func encodeCapabilities(list []capability) apix.Output {
	doc := importDocURL
	out := make([]capabilityWire, 0, len(list))
	for _, c := range list {
		wire := capabilityWire{
			Title: c.option.Title, ID: c.option.ID, Triggers: options(c.triggers), Scopes: options(c.scopes),
			Actions: make([]actionWire, 0, len(c.actions)),
		}
		for _, action := range c.actions {
			wire.Actions = append(wire.Actions, actionWire{
				Title: action.title, ID: action.id, DocURL: &doc, Description: &action.description,
			})
		}
		out = append(out, wire)
	}
	return apix.Output{Body: out}
}
