#!/usr/bin/env bash
# Give Gradle the Play upload key from the android_upload_key variable group.
# The key first signs a throwaway file: a wrong key, alias or password stops the
# build here, not after the compile or at Google Play. Update the fingerprint
# together with the upload key (Play Console > App integrity > Upload key certificate).
set -euo pipefail

play_upload_cert_sha1='B7:A8:0E:1E:3F:15:7A:05:28:92:26:A2:44:5B:2D:AE:6D:E6:E9:5A'

fail() {
  echo "Android upload key: $1. Refusing to build." >&2
  exit 1
}

for name in ANDROID_UPLOAD_KEYSTORE_BASE64 CM_KEYSTORE_PASSWORD CM_KEY_ALIAS CM_KEY_PASSWORD CM_ENV; do
  [[ -n "${!name:-}" ]] || fail "$name is missing"
done

PATH="${JAVA_HOME:+$JAVA_HOME/bin:}$PATH"
umask 077
directory="$(mktemp -d "${TMPDIR:-/tmp}/upload-key.XXXXXX")"
trap 'rm -rf "$directory"' EXIT
keystore="$directory/keystore"
probe="$directory/probe.zip"

printf '%s' "$ANDROID_UPLOAD_KEYSTORE_BASE64" | base64 --decode > "$keystore" 2>/dev/null || fail "the keystore is not base64"
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1], "w").writestr("probe.txt", "probe")' "$probe"
# The build log is shared, and these tools repeat the alias in their errors.
jarsigner -keystore "$keystore" -storepass:env CM_KEYSTORE_PASSWORD -keypass:env CM_KEY_PASSWORD \
  "$probe" "$CM_KEY_ALIAS" > /dev/null 2>&1 || fail "the keystore, alias and passwords do not fit together"
signer="$(LC_ALL=C keytool -printcert -jarfile "$probe" 2>/dev/null | sed -n 's/^[[:space:]]*SHA1: //p')"
[[ "$signer" == "$play_upload_cert_sha1" ]] || fail "the certificate is ${signer:-none}, Google Play expects $play_upload_cert_sha1"

rm -f "$probe"
trap - EXIT
echo "CM_KEYSTORE_PATH=$keystore" >> "$CM_ENV"
echo "android_upload_key sha1=$signer"
