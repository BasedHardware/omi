package main

import (
	"cmp"
	"encoding/json"
	"io"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type manifestRoute struct {
	Unit         string `json:"unit"`
	Method       string `json:"method"`
	Path         string `json:"path"`
	Effect       string `json:"effect"`
	AuthActivity string `json:"auth_activity"`
	Mountable    bool   `json:"mountable_in_mode"`
}

func (reg registry) dumpRoutes(out io.Writer, mode SelectionMode, names []string) error {
	if names == nil {
		for _, d := range reg {
			names = append(names, d.Declaration.Name)
		}
	}
	rows := make([]manifestRoute, 0)
	if len(names) > 0 {
		// Resolve at full capability so excluded routes remain visible. Never bind.
		selected, err := reg.resolve(ModeFull, names)
		if err != nil {
			return err
		}
		for _, d := range selected {
			for _, r := range d.Declaration.Routes {
				rows = append(rows, d.manifestRow(mode, r))
			}
		}
	}
	slices.SortFunc(rows, func(a, b manifestRoute) int {
		return cmp.Or(cmp.Compare(a.Unit, b.Unit), cmp.Compare(a.Method, b.Method), cmp.Compare(a.Path, b.Path))
	})
	return json.NewEncoder(out).Encode(rows)
}

func (d UnitDescriptor) manifestRow(mode SelectionMode, r apix.Route) manifestRoute {
	e := r.Policy.Effect
	row := manifestRoute{Unit: d.Declaration.Name, Method: r.Method, Path: r.Pattern,
		Mountable: mode == ModeFull || (mode == ModeReadOnly && d.Mode == ModeReadOnly && e == apix.EffectPureRead && r.Policy.AuthActivity == apix.AuthReadOnly)}
	switch r.Policy.AuthActivity {
	case apix.AuthReadOnly:
		row.AuthActivity = "read_only"
	case apix.AuthWithActivityHooks:
		row.AuthActivity = "with_activity_hooks"
	}
	switch e {
	case apix.EffectPureRead:
		row.Effect = "pure_read"
	case apix.EffectReadWithCache:
		row.Effect = "read_with_cache"
	case apix.EffectMutation:
		row.Effect = "mutation"
	case apix.EffectUnclassified:
		row.Effect = "unclassified"
	}
	return row
}
