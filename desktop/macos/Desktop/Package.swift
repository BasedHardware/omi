// swift-tools-version: 6.0
import PackageDescription

// Required macos-26 CI has Swift 6.3 and lacks the iOS/macOS 27 App Intents
// schemas. Signed Codemagic releases and the advisory lane use Swift 6.4,
// where these sources and their tests must be compiled and metadata extracted.
#if compiler(>=6.4)
  let siriSourceExclusions: [String] = []
  let siriTestExclusions: [String] = []
#else
  let siriSourceExclusions = [
    "SiriIntegration/SiriDevProbe.swift",
    "SiriIntegration/SiriDonations.swift",
    "SiriIntegration/SiriEntities.swift",
    "SiriIntegration/SiriIndexHooks.swift",
    "SiriIntegration/SiriIndexLifecycle.swift",
    "SiriIntegration/SiriIndexer.swift",
    "SiriIntegration/SiriIntentService.swift",
    "SiriIntegration/SiriIntents.swift",
    "SiriIntegration/SiriMemoryStorageQueries.swift",
    "SiriIntegration/SiriMemoryCacheWriter.swift",
    "SiriIntegration/SiriNavigation.swift",
    "SiriIntegration/SiriViewAnnotations.swift",
  ]
  let siriTestExclusions = ["SiriIntentServiceTests.swift"]
#endif

// Frameworks such as Sparkle are built into Products/<config>/, but a test bundle's
// generated rpaths only cover PackageFrameworks/. Without this the bundle builds and
// then fails to dlopen, which reads as an unrelated test failure.
// ponytail: one rpath on every test target, rather than working out which ones link
// Sparkle transitively.
let testBundleFrameworkSearchPath = LinkerSetting.unsafeFlags([
  "-Xlinker", "-rpath", "-Xlinker", "@loader_path/../../..",
])

let package = Package(
  name: "Omi Computer",
  platforms: [
    // Candidate v0.12.148 for release planning.
    // Candidate v0.12.148 for release planning.
    .macOS("14.0")
  ],
  dependencies: [
    .package(url: "https://github.com/firebase/firebase-ios-sdk.git", from: "11.0.0"),
    .package(url: "https://github.com/PostHog/posthog-ios.git", from: "3.0.0"),
    .package(url: "https://github.com/groue/GRDB.swift.git", from: "6.24.0"),
    .package(url: "https://github.com/sparkle-project/Sparkle", from: "2.9.0"),
    // Vendored: the upstream GitHub repo returns 404 since 2026-11-18. See
    // ../vendor/onnxruntime-swift-package-manager/VENDORED.md.
    .package(path: "../vendor/onnxruntime-swift-package-manager"),
    .package(
      url: "https://github.com/FluidInference/FluidAudio.git",
      revision: "19600a485baa4998812e4654b70d2bab8f2c9949"
    ),
  ],
  targets: [
    .target(
      name: "ObjCExceptionCatcher",
      path: "ObjCExceptionCatcher",
      publicHeadersPath: "include"
    ),
    .systemLibrary(
      name: "CWebP",
      path: "CWebP",
      pkgConfig: "libwebp",
      providers: [
        .brew(["webp"])
      ]
    ),
    .target(
      name: "OmiSupport",
      path: "Sources/OmiSupport",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ]
    ),
    .target(
      name: "OmiTheme",
      path: "Sources/Theme",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ]
    ),
    .target(
      name: "OmiWAL",
      path: "Sources/OmiWAL",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ]
    ),
    .target(
      name: "VoiceTurnDomain",
      path: "Sources/VoiceTurnDomain",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ]
    ),
    // Launches the official `codex app-server` inside this helper's App Sandbox for
    // the private coach's explicit ChatGPT sharing. Signed separately by run.sh.
    .executableTarget(
      name: "OmiCoachShareHelper",
      path: "OmiCoachShareHelper",
      exclude: ["Info.plist"],
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ],
      // A sandboxed command-line tool needs an embedded CFBundleIdentifier, or
      // libsecinit traps before main because it cannot name the container.
      linkerSettings: [
        .unsafeFlags([
          "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist",
          "-Xlinker", Context.packageDirectory + "/OmiCoachShareHelper/Info.plist",
        ])
      ]
    ),
    .executableTarget(
      name: "Omi Computer",
      dependencies: [
        "ObjCExceptionCatcher",
        "CWebP",
        "OmiSupport",
        "OmiTheme",
        "OmiWAL",
        "VoiceTurnDomain",
        .product(name: "FirebaseCore", package: "firebase-ios-sdk"),
        .product(name: "FirebaseAuth", package: "firebase-ios-sdk"),
        .product(name: "PostHog", package: "posthog-ios"),
        .product(name: "GRDB", package: "GRDB.swift"),
        .product(name: "Sparkle", package: "Sparkle"),
        .product(name: "onnxruntime", package: "onnxruntime-swift-package-manager"),
        .product(name: "FluidAudio", package: "FluidAudio"),
      ],
      path: "Sources",
      exclude: [
        "GoogleService-Info-Dev.plist",
        "GoogleService-Info-Local.plist",
        "Theme",
        "OmiSupport",
        "OmiWAL",
        "VoiceTurnDomain",
        "Bluetooth/ARCHITECTURE.md",
        "FloatingControlBar/ARCHITECTURE.md",
        "MainWindow/Pages/MemoryGraph/ARCHITECTURE.md",
      ] + siriSourceExclusions,
      resources: [
        .process("GoogleService-Info.plist"),
        // Bundles everything under Resources/ (incl. *_logo.png brand marks,
        // signin_bg.png, provider-native VoicePhrases/*.wav, Resources/Fonts/*.ttf —
        // Geist / Geist Mono — and
        // Resources/Fonts/*.otf — Open Runde, the glass display face — and
        // Resources/Sounds/*.m4a, the generated onboarding cinematic audio,
        // Resources/three-doors.html, the onboarding ask-demo page, and
        // Resources/ProductKnowledge/, the shipped desktop product guide).
        // NOTE: SwiftPM caches the resource manifest, so new files added to
        // Resources/ are only picked up when the manifest regenerates — editing
        // this file forces incremental builds to re-scan and include them.
        .process("Resources"),
      ],
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ]
    ),
    .testTarget(
      name: "Omi ComputerTests",
      dependencies: [
        .target(name: "Omi Computer"),
        "OmiSupport",
        "OmiTheme",
        "OmiWAL",
        "VoiceTurnDomain",
      ],
      path: "Tests",
      exclude: [
        "fixtures",
        "SemanticFeatureSentinels",
        "OmiSupportTests",
        "OmiWALTests",
        "VoiceTurnDomainTests",
      ] + siriTestExclusions,
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ],
      linkerSettings: [testBundleFrameworkSearchPath]
    ),
    .testTarget(
      name: "OmiSupportTests",
      dependencies: ["OmiSupport"],
      path: "Tests/OmiSupportTests",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ],
      linkerSettings: [testBundleFrameworkSearchPath]
    ),
    .testTarget(
      name: "OmiWALTests",
      dependencies: ["OmiWAL"],
      path: "Tests/OmiWALTests",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete", "-warnings-as-errors"])
      ],
      linkerSettings: [testBundleFrameworkSearchPath]
    ),
    .testTarget(
      name: "VoiceTurnDomainTests",
      dependencies: [
        .target(name: "Omi Computer"),
        "VoiceTurnDomain",
      ],
      path: "Tests/VoiceTurnDomainTests",
      linkerSettings: [testBundleFrameworkSearchPath]
    ),
    // Compile-only target for the semantic feature probes. Keeping this as a
    // regular target lets the negative-control script build just these two
    // sources instead of asking SwiftPM to compile every test bundle.
    .target(
      name: "SemanticFeatureSentinels",
      dependencies: [],
      path: "Tests/SemanticFeatureSentinels",
      swiftSettings: [
        .unsafeFlags(["-strict-concurrency=complete"])
      ],
    ),
  ],
  swiftLanguageModes: [.v6]
)
