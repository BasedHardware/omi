import Foundation

// Native voice question kept while no Flutter engine runs: its file must carry the same headerless
// frames Dart's voice session collects, and a tap with no audio must not leave a file behind.
@main
struct OmiPendingVoiceQuestionTest {
    static func main() throws {
        precondition(OmiPendingVoiceQuestion.isSingleTap(Data([1, 0, 0, 0])))
        precondition(OmiPendingVoiceQuestion.isSingleTap(Data([1, 0, 0, 0, 9])))
        precondition(!OmiPendingVoiceQuestion.isSingleTap(Data([2, 0, 0, 0])))
        precondition(!OmiPendingVoiceQuestion.isSingleTap(Data([1, 0, 0])))
        let singleTap = Data([1, 0, 0, 0])
        let doubleTap = Data([2, 0, 0, 0, 9])
        precondition(OmiPendingVoiceQuestion.isDoubleTap(doubleTap))
        precondition(!OmiPendingVoiceQuestion.isDoubleTap(Data([2, 0, 0])))
        precondition(!OmiPendingVoiceQuestion.isDoubleTap(Data([2, 1, 0, 0])))

        let legacyDefault = OmiPendantButtonMapping.resolve(enabled: true, singleTapCode: nil, doubleTapCode: nil)
        precondition(legacyDefault.isAskTrigger(singleTap))
        precondition(!legacyDefault.isAskTrigger(doubleTap))
        precondition(!legacyDefault.isAskTrigger(Data([3, 0, 0, 0])))

        let legacyDoubleAsk = OmiPendantButtonMapping.resolve(enabled: true, singleTapCode: nil, doubleTapCode: 3)
        precondition(!legacyDoubleAsk.isAskTrigger(singleTap))
        precondition(legacyDoubleAsk.isAskTrigger(doubleTap))

        let singleOffDoubleMute = OmiPendantButtonMapping.resolve(enabled: true, singleTapCode: 4, doubleTapCode: 1)
        precondition(!singleOffDoubleMute.isAskTrigger(singleTap))
        precondition(!singleOffDoubleMute.isAskTrigger(doubleTap))

        let disabled = OmiPendantButtonMapping.resolve(enabled: false, singleTapCode: 3, doubleTapCode: 3)
        precondition(!disabled.isAskTrigger(singleTap))
        precondition(!disabled.isAskTrigger(doubleTap))

        let suiteName = "omi.button.mapping.test.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }
        precondition(OmiPendantButtonMapping.fromUserDefaults(defaults).isAskTrigger(singleTap))
        defaults.set(3, forKey: "flutter.doubleTapAction")
        precondition(OmiPendantButtonMapping.fromUserDefaults(defaults).isAskTrigger(doubleTap))
        precondition(!OmiPendantButtonMapping.fromUserDefaults(defaults).isAskTrigger(singleTap))
        defaults.set(4, forKey: "flutter.singleTapAction")
        defaults.set(1, forKey: "flutter.doubleTapAction")
        precondition(!OmiPendantButtonMapping.fromUserDefaults(defaults).isAskTrigger(singleTap))
        precondition(!OmiPendantButtonMapping.fromUserDefaults(defaults).isAskTrigger(doubleTap))
        defaults.set(3, forKey: "flutter.singleTapAction")
        defaults.set(false, forKey: "flutter.omiButtonActionsEnabled")
        precondition(!OmiPendantButtonMapping.fromUserDefaults(defaults).isAskTrigger(singleTap))

        let started = Date(timeIntervalSince1970: 1_797_000_000.5)
        var question = OmiPendingVoiceQuestion(ownerUid: "owner", peripheralUuid: "PENDANT-1", startedAt: started)
        precondition(question.encoded() == nil, "no audio, no file")

        question.append(packet: Data([0, 0, 0]))  // header only
        question.append(packet: Data([7, 0, 0, 10, 11, 12]))
        // A slice of a larger buffer: its indices do not start at 0.
        let buffer = Data([99, 99, 8, 0, 0, 20, 21])
        question.append(packet: buffer[2...])
        precondition(question.frames == [Data([10, 11, 12]), Data([20, 21])], "\(question.frames)")

        let decoded = try JSONSerialization.jsonObject(with: question.encoded()!) as! [String: Any]
        precondition(decoded["version"] as? Int == 1)
        precondition(decoded["owner_uid"] as? String == "owner")
        precondition(decoded["peripheral_uuid"] as? String == "PENDANT-1")
        precondition((decoded["created_at_ms"] as? NSNumber)?.int64Value == 1_797_000_000_500)
        precondition(decoded["frames"] as? [String] == ["CgsM", "FBU="])

        var long = OmiPendingVoiceQuestion(ownerUid: "owner", peripheralUuid: "PENDANT-1", startedAt: started)
        for _ in 0..<2500 { long.append(packet: Data([0, 0, 0, 1])) }
        precondition(long.frames.count == 2000, "frame cap")

        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("omi-pending-voice-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let empty = OmiPendingVoiceQuestion(ownerUid: "owner", peripheralUuid: "PENDANT-1", startedAt: started)
        precondition(!empty.save(in: directory))
        precondition(!FileManager.default.fileExists(atPath: directory.path), "an empty question writes nothing")
        precondition(question.save(in: directory))
        let files = try FileManager.default.contentsOfDirectory(atPath: directory.path)
        precondition(files.count == 1 && files[0].hasPrefix("1797000000500-") && files[0].hasSuffix(".json"), "\(files)")
        precondition(!question.save(in: nil))
        precondition(OmiPendingVoiceQuestion.directory()?.lastPathComponent == "pendant-voice-pending")
        print("ok")
    }
}
