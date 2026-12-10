import Foundation

extension AppState {
  func applyRefactorSpeakerEvent(_ raw: [String: Any]) {
    guard let speakerID = raw["speaker_id"] as? Int, speakerID >= 0,
      let personID = raw["person_id"] as? String
    else { return }
    liveSpeakerPersonMap[speakerID] = personID
  }
}
