// string_utils.dart

import 'dart:convert';

String padBase64(String rawBase64) {
  return (rawBase64.length % 4 > 0) ? rawBase64 += List.filled(4 - (rawBase64.length % 4), "_").join("") : rawBase64;
}

String decodeBase64(String data) {
  return utf8.decode(base64.decode(padBase64(data)));
}

String tryDecodingText(String text) {
  try {
    return utf8.decode(text.toString().codeUnits);
  } catch (e) {
    return text;
  }
}
