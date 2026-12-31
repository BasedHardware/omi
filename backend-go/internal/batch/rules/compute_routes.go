package rules

import (
	"errors"
	"math"
	"strings"
)

// VendorRoute identifies a route in a vendor table, including local GPU work.
type VendorRoute string

// Routes admitted by the Python vendor table.
const (
	RouteGPU      VendorRoute = "gpu"
	RouteModulate VendorRoute = VendorRoute(VendorModulate)
	RouteSoniox   VendorRoute = VendorRoute(VendorSoniox)
)

const (
	gpuSupported   = "gpu_supported"
	gpuUnsupported = "gpu_unsupported"
	defaultRow     = "*"
)

// CohereServes reports the only languages the Cohere lane may take. The model answers other languages with
// invented text instead of failing, so an undeclared language or Hong Kong and Macau Chinese, usually spoken
// as Cantonese, stays with a vendor.
func CohereServes(language string) bool {
	tag := strings.ReplaceAll(strings.ToLower(language), "_", "-")
	base, region, _ := strings.Cut(tag, "-")
	switch base {
	case "ja", "ko", "ar", "vi":
		return true
	case "zh":
		return !strings.Contains("-"+region+"-", "-hk-") && !strings.Contains("-"+region+"-", "-mo-")
	}
	return false
}

// VendorRouteConfig specifies limits and primary eligibility. Nil numeric
// values are explicit unset choices. Decode the exact Python schema at the edge.
type VendorRouteConfig struct {
	Price, DailyAudioHoursCap, MonthlyBudget *float64
	FailoverOnly                             bool
	SpeakerTurns                             string
}

// VendorRouteOption is a row entry with its quality classification.
type VendorRouteOption struct {
	Route                      VendorRoute
	QualityTier, QualitySource string
}

// VendorRouteRow gives the route options for a language or capability class.
type VendorRouteRow struct {
	LanguageClass string
	Options       []VendorRouteOption
}

// VendorRouteTable is the decoded vendor routing policy.
type VendorRouteTable struct {
	SchemaVersion   int
	Version         string
	Selection       string
	GPUFloorPercent float64
	Routes          map[VendorRoute]VendorRouteConfig
	Rows            []VendorRouteRow
}

// ValidateVendorRouteTable validates a decoded table. Wire key/type validation
// and configured/last-valid/built-in selection remain with the policy reader.
// vendor_route_contracts.py:101–151,163–201,218–247.
func ValidateVendorRouteTable(table VendorRouteTable) error {
	if table.SchemaVersion != 1 || !validRouteToken(table.Version) ||
		(table.Selection != "ordered" && table.Selection != "cheapest") ||
		!(table.GPUFloorPercent >= 0 && table.GPUFloorPercent <= 100) || len(table.Routes) == 0 {
		return errors.New("invalid vendor route table header")
	}
	for route, config := range table.Routes {
		if !validRouteConfig(route, config, table.Selection == "cheapest") {
			return errors.New("invalid vendor route config")
		}
	}
	seenRows := make(map[string]bool, len(table.Rows))
	for _, row := range table.Rows {
		if seenRows[row.LanguageClass] || !validRouteRow(row, table.Routes) {
			return errors.New("invalid vendor route row")
		}
		seenRows[row.LanguageClass] = true
	}
	if !seenRows[defaultRow] {
		return errors.New("missing default vendor route row")
	}
	return nil
}

func validRouteConfig(route VendorRoute, config VendorRouteConfig, requirePrice bool) bool {
	if route != RouteGPU && !validVendorService(VendorService(route)) {
		return false
	}
	if route == RouteGPU && (config.DailyAudioHoursCap != nil || config.MonthlyBudget != nil || config.FailoverOnly) {
		return false
	}
	return config.SpeakerTurns == "discard" && (!requirePrice || config.Price != nil) &&
		boundedRouteNumber(config.Price, 10) &&
		boundedRouteNumber(config.DailyAudioHoursCap, math.MaxFloat64) &&
		boundedRouteNumber(config.MonthlyBudget, math.MaxFloat64)
}

func boundedRouteNumber(number *float64, bound float64) bool {
	return number == nil || (*number >= 0 && *number <= bound)
}

func validRouteRow(row VendorRouteRow, configs map[VendorRoute]VendorRouteConfig) bool {
	class := row.LanguageClass
	exact := exactLanguageClass(class)
	if !exact && class != gpuSupported && class != gpuUnsupported && class != defaultRow {
		return false
	}
	seen := make(map[VendorRoute]bool, len(row.Options))
	hasPrimary := false
	for _, option := range row.Options {
		config, exists := configs[option.Route]
		if !exists || seen[option.Route] || !validRouteOption(option) ||
			(option.Route == RouteGPU && (class == gpuUnsupported || (exact && !gpuSupports(class)))) {
			return false
		}
		hasPrimary = hasPrimary || !config.FailoverOnly
		seen[option.Route] = true
	}
	return hasPrimary
}

func validRouteOption(option VendorRouteOption) bool {
	switch option.QualityTier {
	case "accepted", "fallback", "unproven":
		return validRouteToken(option.QualitySource)
	default:
		return false
	}
}

func exactLanguageClass(class string) bool {
	return class == "multi" || ((len(class) == 2 || len(class) == 3) &&
		strings.IndexFunc(class, func(r rune) bool { return r < 'a' || r > 'z' }) == -1)
}

func validRouteToken(token string) bool {
	if len(token) == 0 || len(token) > 40 {
		return false
	}
	for index, r := range token {
		if r >= 'a' && r <= 'z' || r >= '0' && r <= '9' {
			continue
		}
		if index == 0 || (r != '.' && r != '_' && r != '-') {
			return false
		}
	}
	return true
}

// CapableVendorRoutes returns the options of the exact, capability or default
// row, in that precedence, after capability filtering. The shell applies its
// configured eligibility, economics and health policy to that set.
// vendor_route_contracts.py:80–98,249–263.
func CapableVendorRoutes(table VendorRouteTable, language string) []VendorRouteOption {
	base, _, _ := strings.Cut(strings.ReplaceAll(language, "_", "-"), "-")
	base = strings.ToLower(base)
	if base == "" {
		base = "multi"
	}
	capability := gpuUnsupported
	if gpuSupports(strings.TrimSpace(base)) {
		capability = gpuSupported
	}
	for _, class := range []string{base, capability, defaultRow} {
		for _, row := range table.Rows {
			if row.LanguageClass == class {
				return capableRouteOptions(row.Options, strings.TrimSpace(base))
			}
		}
	}
	return nil
}

func capableRouteOptions(options []VendorRouteOption, language string) []VendorRouteOption {
	var capable []VendorRouteOption
	for _, option := range options {
		if (option.Route == RouteGPU && gpuSupports(language)) || validVendorService(VendorService(option.Route)) {
			capable = append(capable, option)
		}
	}
	return capable
}

// isParakeetLanguage describes the deployed prerecorded model's known
// languages (config/stt_provider_policy.py:166–202); multi is its auto mode.
func isParakeetLanguage(language string) bool {
	switch language {
	case "bg", "hr", "cs", "da", "nl", "en", "et", "fi", "fr", "de", "el", "hu", "it",
		"lt", "lv", "mt", "pl", "pt", "ro", "ru", "sk", "sl", "es", "sv", "uk":
		return true
	default:
		return false
	}
}

func gpuSupports(language string) bool {
	return language == "multi" || isParakeetLanguage(language)
}
