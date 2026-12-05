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
}
