#!/usr/bin/env python3
"""Patch the exact mcumgr_flutter 0.4.2 Swift source during pod installation."""

import hashlib
import os
from pathlib import Path
import sys
import tempfile

ORIGINAL_SHA256 = 'e7ae8ce66fcdaacff6b6a10c73ca73fe0afd01ad2e471944c0e5b96edda5854d'
# Output of REPLACEMENTS alone. Pod install patches in place, so existing pub caches hold it.
INIT_PATCHED_SHA256 = '765a6d0552af75a0dae63a7e5269bee58226bb9c6eefca5bf207c5301f007833'
PATCHED_SHA256 = '5b08c3fb6e26657f0655541f87f21980111170d85bb61b402df4b77dd45b0b13'

REPLACEMENTS = (
    (
        """\
            centralManager = CBCentralManager()
            centralManager?.delegate = self
           \x20
            initManagerResultQueue.enqueue((call: call, result: result))""",
        """\
            initManagerResultQueue.enqueue((call: call, result: result))
            centralManager = CBCentralManager(delegate: self, queue: nil)""",
    ),
    (
        """\
        case .unauthorized:
            while let managerRequest = initManagerResultQueue.dequeue() {
                let error = FlutterError(code: ErrorCode.wrongArguments.rawValue, message: "Bluetooth is unauthorized", details: managerRequest.call.debugDetails)
                managerRequest.result(error)""",
        """\
        case .unauthorized:
            while let managerRequest = initManagerResultQueue.dequeue() {
                handlePostponedCall(call: managerRequest.call, result: managerRequest.result, central: central)""",
    ),
    (
        '    private func handlePostponedCall(call: FlutterMethodCall, result: FlutterResult, central: CBCentralManager) {',
        """\
    private var supportsAccessoryBluetooth: Bool {
        guard #available(iOS 18.0, *) else { return false }
        let transports = Bundle.main.object(forInfoDictionaryKey: "NSAccessorySetupKitSupports") as? [String]
        return transports?.contains("Bluetooth") == true
    }

    private func handlePostponedCall(
        call: FlutterMethodCall,
        result: @escaping FlutterResult,
        central: CBCentralManager,
        retryRetrieval: Bool = true
    ) {""",
    ),
    (
        '        if let peripheral = central.retrievePeripherals(withIdentifiers: [uuid]).first {',
        """\
        // A per-accessory grant can expose the peripheral even when
        // CoreBluetooth reports no app-wide Bluetooth authorization.
        let state = central.state
        let unavailableMessage: String?
        switch state {
        case .poweredOff: unavailableMessage = "Bluetooth is powered off"
        case .unsupported: unavailableMessage = "Unsupported bluetooth state"
        case .unauthorized where !supportsAccessoryBluetooth: unavailableMessage = "Bluetooth is unauthorized"
        default: unavailableMessage = nil
        }
        if let message = unavailableMessage {
            result(FlutterError(code: ErrorCode.wrongArguments.rawValue, message: message, details: call.debugDetails))
            return
        }
        if let peripheral = central.retrievePeripherals(withIdentifiers: [uuid]).first {""",
    ),
    (
        """\
        } else {
            let error = FlutterError(code: ErrorCode.wrongArguments.rawValue, message: "Can not retreive peripheral to update", details: call.debugDetails)
            result(error)
        }""",
        """\
        } else if retryRetrieval {
            DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(250)) {
                self.handlePostponedCall(call: call, result: result, central: central, retryRetrieval: false)
            }
        } else {
            let message = state == .unauthorized ? "Bluetooth is unauthorized" : "Can not retreive peripheral to update"
            result(FlutterError(code: ErrorCode.wrongArguments.rawValue, message: message, details: call.debugDetails))
        }""",
    ),
)

# The plugin creates its own CBCentralManager on the first initializeUpdateManager call. Created
# while the app is in the background (the screen locked during the download), it can report
# poweredOff before poweredOn, and the plugin failed the update on that first state.
POWERED_OFF_REPLACEMENTS = (
    (
        """\
        case .poweredOff:
            while let managerRequest = initManagerResultQueue.dequeue() {
                let error = FlutterError(code: ErrorCode.wrongArguments.rawValue, message: "Bluetooth is powered off", details: managerRequest.call.debugDetails)
                managerRequest.result(error)
            }""",
        """\
        case .poweredOff:
            // A new central can report poweredOff before poweredOn. Fail
            // queued requests only if Bluetooth is still not on.
            DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(2)) { [weak self] in
                guard let self, central.state != .poweredOn else { return }
                while let managerRequest = self.initManagerResultQueue.dequeue() {
                    let error = FlutterError(code: ErrorCode.wrongArguments.rawValue, message: "Bluetooth is powered off", details: managerRequest.call.debugDetails)
                    managerRequest.result(error)
                }
            }""",
    ),
)


def _apply(text: str, replacements) -> str:
    for before, after in replacements:
        if text.count(before) != 1:
            raise ValueError("Expected one occurrence of the mcumgr_flutter patch anchor")
        text = text.replace(before, after)
    return text


def patch(source: bytes) -> bytes:
    digest = hashlib.sha256(source).hexdigest()
    if digest == PATCHED_SHA256:
        return source
    if digest not in (ORIGINAL_SHA256, INIT_PATCHED_SHA256):
        raise ValueError(f"Pinned mcumgr_flutter Swift source changed (SHA-256 {digest})")

    patched = source.decode()
    if digest == ORIGINAL_SHA256:
        patched = _apply(patched, REPLACEMENTS)
        if hashlib.sha256(patched.encode()).hexdigest() != INIT_PATCHED_SHA256:
            raise ValueError("Unexpected mcumgr_flutter patch output")
    result = _apply(patched, POWERED_OFF_REPLACEMENTS).encode()
    if hashlib.sha256(result).hexdigest() != PATCHED_SHA256:
        raise ValueError("Unexpected mcumgr_flutter patch output")
    return result


def patch_file(path: Path) -> None:
    original = path.read_bytes()
    patched = patch(original)
    if patched == original:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(patched)
            output.close()
            temporary.chmod(path.stat().st_mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: patch_mcumgr_ios_init.py SWIFT_SOURCE")
    path = Path(sys.argv[1])
    try:
        patch_file(path)
    except (OSError, ValueError) as error:
        sys.exit(f"mcumgr_flutter iOS patch failed: {error}")
    print(f"mcumgr_flutter iOS patch verified: {path.name}")
