package rules

import (
	"maps"
	"slices"
)

func (p CredentialPolicy) clone() CredentialPolicy {
	p.FallbackEligible = slices.Clone(p.FallbackEligible)
	p.NeverFallback = slices.Clone(p.NeverFallback)
	return p
}

func (l Lane) clone() Lane {
	l.Credential = l.Credential.clone()
	return l
}

func (r Route) clone() Route {
	r.Credential = r.Credential.clone()
	r.Fallbacks = slices.Clone(r.Fallbacks)
	r.Fallback.FallbackOn = slices.Clone(r.Fallback.FallbackOn)
	r.Fallback.NeverFallbackOn = slices.Clone(r.Fallback.NeverFallbackOn)
	if r.ProviderOptions != nil {
		r.ProviderOptions, _ = asObject(deepCopy(r.ProviderOptions))
	}
	return r
}

func (t CacheTable) clone() CacheTable {
	t.Lanes = maps.Clone(t.Lanes)
	t.Prefixes = slices.Clone(t.Prefixes)
	return t
}

// Clone returns an independent copy of the configuration.
func (c Config) Clone() Config {
	c.Lanes = maps.Clone(c.Lanes)
	for id, lane := range c.Lanes {
		c.Lanes[id] = lane.clone()
	}
	c.Routes = maps.Clone(c.Routes)
	for id, route := range c.Routes {
		c.Routes[id] = route.clone()
	}
	c.Cache.Global = c.Cache.Global.clone()
	c.Cache.Providers = maps.Clone(c.Cache.Providers)
	for provider, table := range c.Cache.Providers {
		c.Cache.Providers[provider] = table.clone()
	}
	c.RateCards = slices.Clone(c.RateCards)
	c.ImageRateCards = slices.Clone(c.ImageRateCards)
	c.PT.Anchors = maps.Clone(c.PT.Anchors)
	c.PT.ReservationModels = slices.Clone(c.PT.ReservationModels)
	c.PT.PinModels = slices.Clone(c.PT.PinModels)
	c.PT.InactiveDestinations = maps.Clone(c.PT.InactiveDestinations)
	return c
}
