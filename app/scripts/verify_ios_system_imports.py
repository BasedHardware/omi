#!/usr/bin/env python3
"""Check system load commands in each exported iOS IPA before TestFlight publishing."""

import argparse
import plistlib
import struct
import zipfile
from pathlib import Path, PurePosixPath

# Conservative baseline for iOS 15.1. Public framework names and the dylibs
# used by our binaries already present in the iPhoneOS14.5.sdk linker stubs.
# Source file names only, pinned Git tree in xybp888/iOS-SDKs:
# https://api.github.com/repos/xybp888/iOS-SDKs/git/trees/cceffb36b1d485459d36ed60c3c3dfd06237efef
# New strong system imports require an explicit availability check. Do not
# infer runtime support from the build SDK or a dylib's compatibility_version.
FRAMEWORKS = """
ARKit AVFAudio AVFoundation AVKit Accelerate Accessibility Accounts AdServices AdSupport AddressBook
AddressBookUI AppClip AppTrackingTransparency AssetsLibrary AudioToolbox AuthenticationServices
AutomaticAssessmentConfiguration BackgroundTasks BusinessChat CFNetwork CallKit CarPlay ClassKit
ClockKit CloudKit Combine Contacts ContactsUI CoreAudio CoreAudioKit CoreBluetooth CoreData
CoreFoundation CoreGraphics CoreHaptics CoreImage CoreLocation CoreMIDI CoreML CoreMedia CoreMotion
CoreNFC CoreServices CoreSpotlight CoreTelephony CoreText CoreVideo CryptoKit CryptoTokenKit
DeveloperToolsSupport DeviceCheck EventKit EventKitUI ExposureNotification ExternalAccessory
FileProvider FileProviderUI Foundation GLKit GSS GameController GameKit GameplayKit HealthKit
HealthKitUI HomeKit IOKit IOSurface IdentityLookup IdentityLookupUI ImageCaptureCore ImageIO Intents
IntentsUI JavaScriptCore LinkPresentation LocalAuthentication MLCompute MapKit MediaAccessibility
MediaPlayer MediaSetup MediaToolbox MessageUI Messages Metal MetalKit MetalPerformanceShaders
MetalPerformanceShadersGraph MetricKit MobileCoreServices ModelIO MultipeerConnectivity
NaturalLanguage NearbyInteraction Network NetworkExtension NewsstandKit NotificationCenter OSLog
OpenAL OpenGLES PDFKit PassKit PencilKit Photos PhotosUI PushKit QuartzCore QuickLook
QuickLookThumbnailing RealityKit ReplayKit SafariServices SceneKit ScreenTime Security SensorKit
Social SoundAnalysis Speech SpriteKit StoreKit SwiftUI SystemConfiguration Twitter UIKit
UniformTypeIdentifiers UserNotifications UserNotificationsUI VideoSubscriberAccount VideoToolbox
Vision VisionKit WatchConnectivity WatchKit WebKit WidgetKit _AVKit_SwiftUI
_AuthenticationServices_SwiftUI _HomeKit_SwiftUI _MapKit_SwiftUI _QuickLook_SwiftUI
_SceneKit_SwiftUI _SpriteKit_SwiftUI _StoreKit_SwiftUI iAd
""".split()
DYLIBS = """
libSystem.B libc++.1 libc++abi libcompression libicucore.A libobjc.A libsqlite3 libxml2.2 libz.1
swift/libswiftAVFoundation swift/libswiftAccelerate swift/libswiftCallKit swift/libswiftCompression
swift/libswiftCore swift/libswiftCoreAudio swift/libswiftCoreData swift/libswiftCoreFoundation
swift/libswiftCoreGraphics swift/libswiftCoreImage swift/libswiftCoreLocation swift/libswiftCoreMIDI
swift/libswiftCoreML swift/libswiftCoreMedia swift/libswiftDarwin swift/libswiftDispatch
swift/libswiftFoundation swift/libswiftGLKit swift/libswiftGameplayKit swift/libswiftIntents
swift/libswiftMetal swift/libswiftMetalKit swift/libswiftMetricKit swift/libswiftModelIO
swift/libswiftNaturalLanguage swift/libswiftNetwork swift/libswiftObjectiveC swift/libswiftPhotos
swift/libswiftPhotosUI swift/libswiftQuartzCore swift/libswiftSceneKit swift/libswiftSpriteKit
swift/libswiftUIKit swift/libswiftUniformTypeIdentifiers swift/libswiftWebKit swift/libswiftos
swift/libswiftsimd
""".split()


def framework(name):
    return f"/System/Library/Frameworks/{name}.framework/{name}"


BASELINE = {framework(name) for name in FRAMEWORKS} | {f"/usr/lib/{name}.dylib" for name in DYLIBS}
# Xcode 13.2 release notes (Swift Concurrency back-deployment), WWDC22
# Platforms State of the Union and WWDC24 "Meet AccessorySetupKit".
INTRODUCED = {
    "/usr/lib/swift/libswift_Concurrency.dylib": (15, 0),
    framework("AppIntents"): (16, 0),
    framework("AccessorySetupKit"): (18, 0),
}
IOS_FLOOR = (15, 1)

# mach-o/loader.h. LC_ID_DYLIB is a definition, not an import.
LC_LOAD_WEAK_DYLIB = 0x80000018
REQUIRED = {0xC, 0x8000001F, 0x80000023, 0x20}  # load, reexport, upward, lazy
THIN = {b"\xcf\xfa\xed\xfe": 32, b"\xce\xfa\xed\xfe": 28}
FAT = {b"\xca\xfe\xba\xbe": ">IIIII", b"\xca\xfe\xba\xbf": ">IIQQII"}


def slices(data):
    magic = bytes(data[:4])
    if magic in THIN:
        yield data
        return
    fmt = FAT[magic]
    count = struct.unpack_from(">I", data, 4)[0]
    stride = struct.calcsize(fmt)
    if not count or 8 + stride * count > len(data):
        raise ValueError("invalid universal binary header")
    for i in range(count):
        _, _, start, length, *_ = struct.unpack_from(fmt, data, 8 + stride * i)
        if (
            start < 8 + stride * count
            or start + length > len(data)
            or bytes(data[start : start + 4]) not in THIN
        ):
            raise ValueError("invalid universal binary slice")
        yield data[start : start + length]


def required_imports(image):
    offset = THIN[bytes(image[:4])]
    count, size = struct.unpack_from("<II", image, 16)
    end = offset + size
    if not count or end > len(image):
        raise ValueError("invalid Mach-O command table")
    for _ in range(count):
        cmd, length = struct.unpack_from("<II", image, offset)
        if length < 8 or offset + length > end:
            raise ValueError("invalid Mach-O command size")
        if cmd in REQUIRED or cmd == LC_LOAD_WEAK_DYLIB:
            name_offset = struct.unpack_from("<I", image, offset + 8)[0]
            if not 24 <= name_offset < length:
                raise ValueError("invalid dylib name offset")
            name, nul, _ = bytes(image[offset + name_offset : offset + length]).partition(b"\0")
            if not name or not nul:
                raise ValueError("missing dylib name")
            if cmd != LC_LOAD_WEAK_DYLIB:
                yield name.decode("utf-8")
        offset += length
    if offset != end:
        raise ValueError("unparsed Mach-O load commands")


def check_ipa(path):
    errors = set()
    with zipfile.ZipFile(path) as archive:
        entries = [f for f in archive.infolist() if f.filename.startswith("Payload/") and not f.is_dir()]
        if len({f.filename for f in entries}) != len(entries):
            raise ValueError("duplicate IPA entry")
        bundles = {}
        expected = set()
        for entry in entries:
            item = PurePosixPath(entry.filename)
            bundle = item.parent
            if item.name != "Info.plist" or bundle.suffix not in (".app", ".appex", ".framework"):
                continue
            info = plistlib.loads(archive.read(entry))
            expected.add(bundle / info["CFBundleExecutable"])
            if bundle.suffix == ".framework":
                continue
            if "WatchOS" in info.get("CFBundleSupportedPlatforms", []) and "Watch" in bundle.parts:
                bundles[bundle] = None
                continue
            minimum = tuple(map(int, info["MinimumOSVersion"].split(".")))
            # Frameworks inherit their host's floor, never the build SDK or their own minimum.
            bundles[bundle] = min(IOS_FLOOR, minimum) if len(bundle.parts) == 2 else minimum
        roots = [p for p in bundles if len(p.parts) == 2 and p.suffix == ".app"]
        if len(roots) != 1:
            raise ValueError("expected one iOS application")
        seen = set()
        runpath_imports = set()
        for entry in entries:
            item = PurePosixPath(entry.filename)
            host = next((p for p in item.parents if p in bundles), None)
            if host is None:
                raise ValueError(f"{item}: missing host bundle")
            floor = bundles[host]
            if floor is None:  # The embedded watch app uses watchOS, not iOS.
                expected.discard(item)
                continue
            with archive.open(entry) as binary:
                magic = binary.read(4)
                if magic not in THIN and magic not in FAT:
                    continue
                data = memoryview(magic + binary.read())
            seen.add(item)
            for image in slices(data):
                for name in required_imports(image):
                    if name.startswith("@rpath/"):
                        runpath_imports.add((item, host, name))
                        continue
                    if name.startswith(("@executable_path/", "@loader_path/")) or name in BASELINE:
                        continue
                    version = INTRODUCED.get(name)
                    if version and floor >= version:
                        continue
                    reason = (
                        f"requires iOS {version[0]}.{version[1]}" if version else "unverified availability"
                    )
                    errors.add(f"{item} (iOS {'.'.join(map(str, floor))}): strong import {name}, {reason}")
        # An @rpath load can resolve to a new system framework or Swift library.
        # Accept only dependencies actually bundled for the executable or its containing app.
        for item, host, name in runpath_imports:
            relative = name.removeprefix("@rpath/")
            if not any(parent / "Frameworks" / relative in seen for parent in (host, roots[0])):
                errors.add(f"{item}: strong import {name} is not bundled, unverified availability")
        if expected - seen:
            raise ValueError(f"missing or invalid bundle executables: {sorted(map(str, expected - seen))}")
        print(f"{path}: checked {len(seen)} iOS Mach-O binaries")
    if errors:
        raise ValueError("\n".join(sorted(errors)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ipa", nargs="+", type=Path)
    for ipa in parser.parse_args().ipa:
        try:
            check_ipa(ipa)
        except (
            KeyError,
            OSError,
            ValueError,
            struct.error,
            zipfile.BadZipFile,
            plistlib.InvalidFileException,
        ) as error:
            parser.error(f"{ipa}: {error}")
