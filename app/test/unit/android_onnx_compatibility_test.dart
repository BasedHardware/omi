import 'dart:ffi';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/on_device/android_onnx_compatibility.dart';

void main() {
  test('only SME without SME2 is unsafe for the bundled ORT kernels', () {
    const sme = 1 << 23;
    const sme2 = 1 << 37;
    expect(supportsBundledOnnx(0), isTrue);
    expect(supportsBundledOnnx(sme | 1), isFalse);
    expect(supportsBundledOnnx(sme | sme2), isTrue);
  });
  test('guard reads Linux capabilities only on Android arm64', () {
    for (final abi in [Abi.androidArm, Abi.androidX64, Abi.iosArm64]) {
      requireCompatibleOnnx(abi: abi, readHwcap2: () => fail('unexpected capability lookup'));
    }
    expect(() => requireCompatibleOnnx(abi: Abi.androidArm64, readHwcap2: () => 1 << 23), throwsUnsupportedError);
    requireCompatibleOnnx(abi: Abi.androidArm64, readHwcap2: () => 0);
    requireCompatibleOnnx(abi: Abi.androidArm64, readHwcap2: () => (1 << 23) | (1 << 37));
  });

  test('a phone whose CPU would crash the engine is not offered on-device transcription', () {
    expect(runsBundledOnnx(abi: Abi.androidArm64, readHwcap2: () => 1 << 23), isFalse);
    expect(runsBundledOnnx(abi: Abi.androidArm64, readHwcap2: () => 0), isTrue);
    expect(runsBundledOnnx(abi: Abi.androidX64, readHwcap2: () => 0), isFalse);
  });
}
