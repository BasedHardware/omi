import Foundation

/// CV1 firmware with the encrypted-link feature serves audio, storage and
/// controls only to a link the pendant has admitted: encrypted, with this
/// phone's bond verified on the pendant. Native work on such a link (capture
/// recovery subscriptions, restored capture) waits until a protected read has
/// succeeded on the current connection; a proof from an earlier connection
/// never counts. The set of such pendants is persisted, so a restored link is
/// gated before Dart has read the pendant's features.
struct OmiBleSecureLinkGate {
    static let featuresServiceUuid = "19B10020-E8F2-537E-4F6C-D104768A1214"
    static let featuresCharUuid = "19B10021-E8F2-537E-4F6C-D104768A1214"
    static let probeServiceUuid = "19B10030-E8F2-537E-4F6C-D104768A1214"
    static let probeCharUuid = "19B10032-E8F2-537E-4F6C-D104768A1214"
    static let encryptedLinkFeature: UInt32 = 1 << 12
    private static let defaultsKey = "ble_secure_link_pendants"

    enum LinkClassification: Equatable {
        case unclassified
        case plain
        case requiresProof
    }

    private let defaults: UserDefaults
    private(set) var pendants: Set<String>
    private var links: [String: Int] = [:]
    private var classifications: [String: LinkClassification] = [:]
    private var verifiedLinks: [String: Int] = [:]
    private var waiting: [String: [() -> Void]] = [:]
    /// Links whose GATT table has the features characteristic, and links whose
    /// features were read in full: every link reads them afresh.
    private var featuresAvailable: [String: Int] = [:]
    private var featuresRead: [String: Int] = [:]
    private var nextLink = 0

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        pendants = Set(defaults.stringArray(forKey: Self.defaultsKey) ?? [])
    }

    /// A new connection: nothing on it is classified or proven, and work held
    /// for an earlier connection is dropped.
    @discardableResult
    mutating func connected(_ uuid: String) -> Int {
        nextLink += 1
        links[uuid] = nextLink
        classifications.removeValue(forKey: uuid)
        verifiedLinks.removeValue(forKey: uuid)
        waiting.removeValue(forKey: uuid)
        featuresAvailable.removeValue(forKey: uuid)
        featuresRead.removeValue(forKey: uuid)
        return nextLink
    }

    /// The connection ended: nothing on it stays admitted, and held work is dropped.
    mutating func disconnected(_ uuid: String) {
        links.removeValue(forKey: uuid)
        classifications.removeValue(forKey: uuid)
        verifiedLinks.removeValue(forKey: uuid)
        waiting.removeValue(forKey: uuid)
        featuresAvailable.removeValue(forKey: uuid)
        featuresRead.removeValue(forKey: uuid)
    }

    /// The current connection, created for a link restored without didConnect.
    mutating func ensureLink(_ uuid: String) -> Int {
        if let link = links[uuid] { return link }
        return connected(uuid)
    }

    func currentLink(_ uuid: String) -> Int? { links[uuid] }

    /// Records whether the discovered GATT table on `link` exposes the CV1
    /// features characteristic. A CV1 pendant not yet persisted in defaults
    /// stays `.unclassified` until its features read completes on this link.
    mutating func observeServices(_ uuid: String, hasFeaturesCharacteristic: Bool, link: Int) {
        guard links[uuid] == link else { return }
        if hasFeaturesCharacteristic { featuresAvailable[uuid] = link }
        if pendants.contains(uuid) {
            classifications[uuid] = .requiresProof
        } else if hasFeaturesCharacteristic {
            if classifications[uuid] == nil {
                classifications[uuid] = .unclassified
            }
        } else {
            classifications[uuid] = .plain
        }
    }

    /// Learns the encrypted-link bit from a features read completed on `link`.
    /// A read from an earlier link is ignored. Returns held work to run when
    /// the features read proves the pendant does not require an encrypted link.
    @discardableResult
    mutating func learnFeatures(_ uuid: String, value: Data, link: Int) -> [() -> Void] {
        guard links[uuid] == link else { return [] }
        guard value.count >= 4 else { return [] }
        featuresRead[uuid] = link
        let bytes = [UInt8](value.prefix(4))
        let features = UInt32(bytes[0]) | UInt32(bytes[1]) << 8 | UInt32(bytes[2]) << 16 | UInt32(bytes[3]) << 24
        if features & Self.encryptedLinkFeature != 0 {
            classifications[uuid] = .requiresProof
            if pendants.insert(uuid).inserted {
                // omi-perf-allow: swift-userdefaults-write-on-main -- tiny set, written once per pendant, and it must be stored before the link is used
                try? SafeDefaults.store(.array(pendants.sorted().map { .string($0) }), forKey: Self.defaultsKey, in: defaults)
            }
            return []
        }
        if pendants.contains(uuid) {
            classifications[uuid] = .requiresProof
            return []
        }
        classifications[uuid] = .plain
        return waiting.removeValue(forKey: uuid) ?? []
    }

    func requiresProof(_ uuid: String) -> Bool {
        pendants.contains(uuid) || classifications[uuid] == .requiresProof
    }

    func needsClassification(_ uuid: String) -> Bool {
        !requiresProof(uuid) && classifications[uuid] == .unclassified
    }

    /// True until the current link has read the features in full, a known
    /// pendant included; the proof read follows it.
    func needsFeatures(_ uuid: String) -> Bool {
        guard let link = links[uuid] else { return false }
        return featuresAvailable[uuid] == link && featuresRead[uuid] != link
    }

    func isVerified(_ uuid: String) -> Bool {
        guard let link = links[uuid] else { return false }
        return verifiedLinks[uuid] == link
    }

    /// True only once the current link is classified plain or proven by a
    /// protected read: a link whose services were not observed yet (state
    /// restoration, an empty preference store) is held, never admitted.
    func isAdmitted(_ uuid: String) -> Bool {
        if requiresProof(uuid) { return isVerified(uuid) }
        return classifications[uuid] == .plain
    }

    /// Native audio notifications and capture repair follow the same rule.
    func isAudioAdmitted(_ uuid: String) -> Bool { isAdmitted(uuid) }

    /// True when the caller may run `action` now; otherwise it is held until
    /// the current connection is classified as plain or proven, and dropped if
    /// that connection ends.
    mutating func admitNow(_ uuid: String, _ action: @escaping () -> Void) -> Bool {
        if isAdmitted(uuid) { return true }
        waiting[uuid, default: []].append(action)
        return false
    }

    /// A protected read succeeded on `link`. Returns the held work for the
    /// caller to run; nothing when `link` is no longer the current connection.
    mutating func proven(_ uuid: String, link: Int) -> [() -> Void] {
        guard links[uuid] == link else { return [] }
        verifiedLinks[uuid] = link
        return waiting.removeValue(forKey: uuid) ?? []
    }
}

/// The identity a GATT read was issued on. A callback settles the read only
/// when it comes from the same peripheral and characteristic objects on the
/// same link; anything else (a replaced peripheral, a rediscovered
/// characteristic, an earlier link) belongs to no waiter.
struct OmiBleReadOwner: Equatable {
    let link: Int?
    let peripheral: ObjectIdentifier
    let characteristic: ObjectIdentifier
}

/// One characteristic's reads. Waiters queue in order and only the head is
/// outstanding; it is bound to its owner when issued, never when queued. A
/// timed-out read's reply is still owed, so nothing else is issued until that
/// reply arrives: it can never settle a later read.
struct OmiBleReadQueue<Waiter> {
    enum Settled {
        case owned(Waiter)
        case lateReply
        case unowned
    }

    private var entries: [(id: UInt64, waiter: Waiter)] = []
    private var issued: (id: UInt64, owner: OmiBleReadOwner)?
    private(set) var expired: OmiBleReadOwner?

    var isEmpty: Bool { entries.isEmpty && expired == nil }

    mutating func append(id: UInt64, waiter: Waiter) {
        entries.append((id, waiter))
    }

    /// The head to issue now: nothing outstanding and no late reply owed.
    func next() -> (id: UInt64, waiter: Waiter)? {
        guard issued == nil, expired == nil else { return nil }
        return entries.first
    }

    mutating func markIssued(id: UInt64, owner: OmiBleReadOwner) {
        guard entries.first?.id == id, issued == nil else { return }
        issued = (id, owner)
    }

    /// Removes an entry that could not be issued (its characteristic or link is gone).
    mutating func remove(id: UInt64) -> Waiter? {
        guard let index = entries.firstIndex(where: { $0.id == id }), issued?.id != id else { return nil }
        return entries.remove(at: index).waiter
    }

    /// A callback from `owner`: the outstanding read's reply, a timed-out read's
    /// late reply, or nothing this queue issued.
    mutating func settle(owner: OmiBleReadOwner) -> Settled {
        if let head = issued, head.owner == owner, entries.first?.id == head.id {
            issued = nil
            return .owned(entries.removeFirst().waiter)
        }
        if expired == owner {
            expired = nil
            return .lateReply
        }
        return .unowned
    }

    /// The outstanding read `id` timed out: its waiter is failed by the caller,
    /// and its owner's reply is still owed.
    mutating func expire(id: UInt64) -> (waiter: Waiter, owner: OmiBleReadOwner)? {
        guard let head = issued, head.id == id, entries.first?.id == id else { return nil }
        issued = nil
        expired = head.owner
        return (entries.removeFirst().waiter, head.owner)
    }

    /// The link ended: every waiter, issued or queued, for the caller to fail.
    mutating func drain() -> [Waiter] {
        let waiters = entries.map(\.waiter)
        entries = []
        issued = nil
        expired = nil
        return waiters
    }
}
