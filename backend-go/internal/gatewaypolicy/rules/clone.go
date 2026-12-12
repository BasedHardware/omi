package rules

import (
	"maps"
	"slices"
)

// Clone returns a deep copy of the configuration.
func (c Config) Clone() Config {
	c.Lanes = maps.Clone(c.Lanes)
	for id, lane := range c.Lanes {
		lane.Credential = lane.Credential.clone()
		c.Lanes[id] = lane
	}
	c.Routes = maps.Clone(c.Routes)
	for id, route := range c.Routes {
		route.Fallbacks = slices.Clone(route.Fallbacks)
		route.ProviderOptions = maps.Clone(route.ProviderOptions)
		for key, value := range route.ProviderOptions {
			route.ProviderOptions[key] = deepCopy(value)
		}
		route.Credential = route.Credential.clone()
		route.Fallback.FallbackOn = slices.Clone(route.Fallback.FallbackOn)
		route.Fallback.NeverFallbackOn = slices.Clone(route.Fallback.NeverFallbackOn)
		c.Routes[id] = route
	}
	c.Cache.Global = c.Cache.Global.clone()
	c.Cache.Providers = maps.Clone(c.Cache.Providers)
	for name, table := range c.Cache.Providers {
		c.Cache.Providers[name] = table.clone()
	}
	c.RateCards = slices.Clone(c.RateCards)
	c.ImageRateCards = slices.Clone(c.ImageRateCards)
	c.PT.Anchors = maps.Clone(c.PT.Anchors)
	c.PT.ReservationModels = slices.Clone(c.PT.ReservationModels)
	c.PT.PinModels = slices.Clone(c.PT.PinModels)
	c.PT.InactiveDestinations = maps.Clone(c.PT.InactiveDestinations)
	return c
}

func (p CredentialPolicy) clone() CredentialPolicy {
	p.FallbackEligible = slices.Clone(p.FallbackEligible)
	p.NeverFallback = slices.Clone(p.NeverFallback)
	return p
}

func (t CacheTable) clone() CacheTable {
	t.Lanes = maps.Clone(t.Lanes)
	t.Prefixes = slices.Clone(t.Prefixes)
	return t
}
