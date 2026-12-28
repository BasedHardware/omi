// Reads the account and expiry claims of a Firebase ID token without verifying it.
//
// Owns the comparisons of tokens: whose account one is for, and which of two for
// the same account lasts longer (the copy Android's native streamer reads). Never
// a trust decision: the backend verifies tokens.

import 'dart:convert';

/// Don't hand a cached bearer from the previous login to the park uploader.
bool idTokenMatchesOwner(String token, String uid) => _claims(token)?.sub == uid;

/// The account [token] is for, or null when it cannot be read.
String? idTokenAccount(String token) => _claims(token)?.sub;

/// True when [stored] is for the same account as [next] and expires later.
bool idTokenOutlives(String stored, String next) {
  final a = _claims(stored);
  final b = _claims(next);
  return a != null && b != null && a.sub == b.sub && a.exp > b.exp;
}

/// When the account of [token] signed in. The same for every token of one sign-in.
int? idTokenSignInTime(String token) => _claims(token)?.signedIn;

({String sub, int exp, int? signedIn})? _claims(String token) {
  final parts = token.split('.');
  if (parts.length != 3) return null;
  try {
    final claims = jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(parts[1]))));
    if (claims is! Map) return null;
    final sub = claims['sub'];
    final exp = claims['exp'];
    final signedIn = claims['auth_time'];
    return sub is String && exp is int ? (sub: sub, exp: exp, signedIn: signedIn is int ? signedIn : null) : null;
  } on FormatException {
    return null;
  }
}
