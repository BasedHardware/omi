// The paired device's product image as its own link status, for the Home header pill and the phone
// mic sheet: full colour while connected, greyed and faded while away. No ring, slash or badge
// carries the link state, and nothing spins around the pendant.

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';

/// [image] is an asset path ([DeviceUtils.getDeviceImageFromBtDevice] and friends). [away] greys
/// and fades it; the change cross-fades in place ([OmiMotion.standard], none under Reduce Motion).
class DeviceGlyph extends StatelessWidget {
  const DeviceGlyph({super.key, required this.image, required this.size, this.away = false});

  final String image;
  final double size;
  final bool away;

  // Luminance weights (Rec. 709): a neutral grey that keeps the product's shape and shading.
  static const ColorFilter _grey = ColorFilter.matrix(<double>[
    0.2126, 0.7152, 0.0722, 0, 0, //
    0.2126, 0.7152, 0.0722, 0, 0, //
    0.2126, 0.7152, 0.0722, 0, 0, //
    0, 0, 0, 1, 0, //
  ]);

  @override
  Widget build(BuildContext context) {
    final picture = Image.asset(image, width: size, height: size, fit: BoxFit.contain);
    return AnimatedOpacity(
      opacity: away ? 0.5 : 1,
      duration: OmiMotion.of(context).standard,
      curve: OmiMotion.standardCurve,
      child: away ? ColorFiltered(colorFilter: _grey, child: picture) : picture,
    );
  }
}
