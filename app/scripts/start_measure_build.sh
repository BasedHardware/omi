#!/usr/bin/env bash
# Test-only branch: build an unsigned app that compares three start-up orders. Uploads nothing.
# Reads INTERCOM_APP_ID and INTERCOM_IOS_API_KEY from the environment and never prints them.
set -euo pipefail
cd "$(dirname "$0")/.."
DERIVED="${1:-$PWD/build/start-measure}"
mkdir -p "$(dirname "$DERIVED")"
bash scripts/install_release_firebase_config.sh
# Xcode wants this file before the build phase that writes it.
cp ios/Config/Prod/GoogleService-Info.plist ios/Runner/GoogleService-Info.plist
umask 077
# Only support chat and the server address; analytics and every other service stay off.
printf 'API_BASE_URL=https://api.omiapi.com/\nINTERCOM_APP_ID=%s\nINTERCOM_IOS_API_KEY=%s\n' \
  "${INTERCOM_APP_ID:-}" "${INTERCOM_IOS_API_KEY:-}" > .env
printf 'API_BASE_URL=https://api.omiapi.com/\n' > .dev.env
umask 022
sh scripts/generate_ios_custom_config.sh ios/Config/Prod/GoogleService-Info.plist ios/Flutter/
flutter pub get > /dev/null
dart run build_runner build --delete-conflicting-outputs --build-filter='lib/env/*.g.dart' > /dev/null
# The filtered run deletes the other generated file, which is checked in.
git checkout -- lib/utils/manifest/manifest.g.dart
bash scripts/verify_prod_env.sh
flutter build ios --no-pub --release --flavor prod --config-only --no-codesign \
  --build-name 1.0.623 --build-number 1 --dart-define=OMI_BUILD_NUMBER=1 --dart-define=OMI_APP_PROFILE=mobile_beta
(cd ios && { diff -q Podfile.lock Pods/Manifest.lock > /dev/null 2>&1 || pod install || pod install --repo-update; } | tail -3)
xcodebuild -workspace ios/Runner.xcworkspace -scheme prod -configuration Release-prod \
  -destination 'generic/platform=iOS' -derivedDataPath "$DERIVED" ONLY_ACTIVE_ARCH=YES ARCHS=arm64 \
  CODE_SIGNING_ALLOWED=NO COMPILER_INDEX_STORE_ENABLE=NO DEBUG_INFORMATION_FORMAT=dwarf build > "$DERIVED.log" 2>&1 ||
  { grep -E 'error: |BUILD FAILED' "$DERIVED.log" | head -20; exit 1; }
rm -f .env .dev.env lib/env/prod_env.g.dart lib/env/dev_env.g.dart
ditto -c -k --keepParent "$DERIVED/Build/Products/Release-prod-iphoneos/Runner.app" "$DERIVED-app.zip"
ls -l "$DERIVED-app.zip"
