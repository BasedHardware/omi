package rules

// The provider styles, in the order Python sends them (utils/static_map.py:61-105): black and
// white in both themes, street and area names kept, POIs, icons and transit off.
const (
	darkStyles = "" +
		"style=element:geometry%7Ccolor:0x161616" +
		"&style=element:labels.icon%7Cvisibility:off" +
		"&style=element:labels.text.fill%7Ccolor:0x7c7c7c" +
		"&style=element:labels.text.stroke%7Ccolor:0x161616" +
		"&style=feature:administrative%7Celement:geometry%7Cvisibility:off" +
		"&style=feature:administrative.land_parcel%7Cvisibility:off" +
		"&style=feature:administrative.neighborhood%7Celement:labels.text.fill%7Ccolor:0x8c8c8c" +
		"&style=feature:landscape.man_made%7Celement:geometry%7Ccolor:0x1b1b1b" +
		"&style=feature:poi%7Cvisibility:off" +
		"&style=feature:poi.park%7Cvisibility:on" +
		"&style=feature:poi.park%7Celement:geometry%7Ccolor:0x1d1d1d" +
		"&style=feature:poi.park%7Celement:labels%7Cvisibility:off" +
		"&style=feature:road%7Celement:geometry.fill%7Ccolor:0x2a2a2a" +
		"&style=feature:road%7Celement:geometry.stroke%7Ccolor:0x1f1f1f" +
		"&style=feature:road.highway%7Celement:geometry.fill%7Ccolor:0x3b3b3b" +
		"&style=feature:road.highway%7Celement:geometry.stroke%7Ccolor:0x2c2c2c" +
		"&style=feature:road.local%7Celement:labels%7Cvisibility:off" +
		"&style=feature:transit%7Cvisibility:off" +
		"&style=feature:water%7Celement:geometry%7Ccolor:0x0a0a0a" +
		"&style=feature:water%7Celement:labels%7Cvisibility:off"
	lightStyles = "" +
		"style=element:geometry%7Ccolor:0xeaeaea" +
		"&style=element:labels.icon%7Cvisibility:off" +
		"&style=element:labels.text.fill%7Ccolor:0x767676" +
		"&style=element:labels.text.stroke%7Ccolor:0xffffff" +
		"&style=feature:administrative%7Celement:geometry%7Cvisibility:off" +
		"&style=feature:administrative.land_parcel%7Cvisibility:off" +
		"&style=feature:administrative.neighborhood%7Celement:labels.text.fill%7Ccolor:0x6e6e6e" +
		"&style=feature:landscape.man_made%7Celement:geometry%7Ccolor:0xe4e4e4" +
		"&style=feature:poi%7Cvisibility:off" +
		"&style=feature:poi.park%7Cvisibility:on" +
		"&style=feature:poi.park%7Celement:geometry%7Ccolor:0xe0e0e0" +
		"&style=feature:poi.park%7Celement:labels%7Cvisibility:off" +
		"&style=feature:road%7Celement:geometry.fill%7Ccolor:0xffffff" +
		"&style=feature:road%7Celement:geometry.stroke%7Ccolor:0xdcdcdc" +
		"&style=feature:road.highway%7Celement:geometry.stroke%7Ccolor:0xc9c9c9" +
		"&style=feature:road.local%7Celement:labels%7Cvisibility:off" +
		"&style=feature:transit%7Cvisibility:off" +
		"&style=feature:water%7Celement:geometry%7Ccolor:0xcfcfcf" +
		"&style=feature:water%7Celement:labels%7Cvisibility:off"
)

// styles returns the style parameters for a theme, joined with "&".
func styles(theme Theme) string {
	switch theme {
	case ThemeDark:
		return darkStyles
	case ThemeLight:
		return lightStyles
	}
	return darkStyles
}
