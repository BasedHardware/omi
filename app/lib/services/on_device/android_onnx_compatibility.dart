import 'dart:ffi';

/// ORT 1.23.2 selects SME2 kernels on CPUs advertising only SME.
bool supportsBundledOnnx(int hwcap2) => (hwcap2 & (1 << 23)) == 0 || (hwcap2 & (1 << 37)) != 0;

int _readHwcap2() {
  final getauxval =
      DynamicLibrary.process().lookupFunction<UnsignedLong Function(UnsignedLong), int Function(int)>('getauxval');
  const atHwcap2 = 26; // Linux auxiliary vector entry AT_HWCAP2.
  return getauxval(atHwcap2);
}

void requireCompatibleOnnx({Abi? abi, int Function() readHwcap2 = _readHwcap2}) {
  if ((abi ?? Abi.current()) == Abi.androidArm64 && !supportsBundledOnnx(readHwcap2())) {
    throw UnsupportedError('Bundled ONNX Runtime requires SME2 on SME devices');
  }
}
