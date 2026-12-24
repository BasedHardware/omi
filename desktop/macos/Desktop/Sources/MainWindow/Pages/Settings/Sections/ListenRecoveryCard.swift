// Manages consent and local-only playback in Transcription settings.
// Bind every operation to the signed-in account and clear playback on sign-out.

import AVFoundation
import OmiTheme
import SwiftUI

struct ListenRecoveryCard: View {
  let root: URL
  @ObservedObject private var auth = AuthState.shared
  @State private var store: ListenRecovery?
  @State private var clips: [ListenRecovery.Clip] = []
  @State private var enabled = false
  @State private var recording = false
  @State private var failed = false
  @State private var deleting: String?
  @State private var confirming = false
  @State private var player: AVAudioPlayer?
  @State private var playing: String?
  @State private var generation = UUID()

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.md) {
      HStack {
        Label("Local audio recovery", systemImage: "lock.shield")
          .scaledFont(size: OmiType.subheading, weight: .medium)
        Spacer()
        Toggle(
          "",
          isOn: Binding(
            get: { enabled },
            set: { value in update { try $0.setEnabled(value) } }
          )
        )
        .labelsHidden()
        .accessibilityLabel("Keep encrypted audio on this device")
        .toggleStyle(OmiToggleStyle())
        .disabled(store == nil || recording)
        .help("Keep encrypted copies of future conversations on this device")
      }
      Text(
        "Keep encrypted copies of conversations on this device for 24 hours, up to 1 GB. Playback stays here and never resends audio. Only turn this on with everyone’s permission."
      )
      .fixedSize(horizontal: false, vertical: true)
      .foregroundStyle(Ink.secondary)
      if failed {
        Text("Couldn’t access local audio. Check your sign-in and device storage, then refresh.")
          .foregroundStyle(Ink.errorRed)
      }
      if store?.paused == true { Text("Cloud storage is full. Uploads are paused.") }
      if recording { Text("Stop recording and refresh to manage the latest copy.") }
      HStack {
        Text(clips.isEmpty ? "No saved audio" : "Saved on this device · Up to 5 minutes per file")
          .foregroundStyle(Ink.secondary)
        Spacer()
        Button("Refresh") { Task { await load() } }
          .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
      ForEach(clips) { clip in
        HStack {
          Text(OmiDateFormat.timestamp(clip.date))
          Spacer()
          Button(playing == clip.id ? "Stop" : "Play") {
            if playing == clip.id { stop() } else { play(clip.id) }
          }
          .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
          Button("Delete") {
            deleting = clip.id
            confirming = true
          }
          .buttonStyle(OmiButtonStyle(.destructive, size: .compact))
        }
      }
    }
    .scaledFont(size: OmiType.body)
    .foregroundStyle(Ink.primary)
    .shellConfirmation(
      isPresented: $confirming, title: "Delete local audio?",
      message: "This permanently removes the copy on this device. This can’t be undone.",
      confirmTitle: "Delete"
    ) {
      guard let deleting else { return }
      stop()
      update { try $0.delete(deleting) }
    }
    .task(id: auth.isSignedIn ? auth.userId : nil) { await load() }
    .onReceive(NotificationCenter.default.publisher(for: .userDidSignOut)) { _ in reset() }
    .onReceive(NotificationCenter.default.publisher(for: .sessionDidInvalidate)) { _ in reset() }
    .onReceive(NotificationCenter.default.publisher(for: .sessionDidAuthenticate)) { _ in
      reset()
      Task { await load() }
    }
    .onDisappear { reset() }
  }

  private func stop() {
    player?.stop()
    player = nil
    playing = nil
  }

  private func reset() {
    generation = UUID()
    stop()
    confirming = false
    deleting = nil
    store = nil
    enabled = false
    recording = false
    failed = false
    clips = []
  }

  private func load() async {
    reset()
    let current = generation
    guard auth.isSignedIn, let user = auth.userId else { return }
    do {
      let header = try await AuthService.shared.getAuthHeader(forceRefresh: false)
      guard generation == current, auth.isSignedIn, auth.userId == user, !Task.isCancelled else { return }
      guard let token = header.split(separator: " ").last,
        AuthService.localUserId(fromIDToken: String(token)) == user
      else { throw CocoaError(.fileReadNoPermission) }
      store = try ListenRecovery(root: root, owner: user)
      update { _ in }
    } catch {
      if current == generation { failed = true }
    }
  }

  private func update(_ action: (ListenRecovery) throws -> Void) {
    guard let store, auth.isSignedIn, let user = auth.userId, store.matches(user) else {
      reset()
      return
    }
    do {
      try action(store)
      enabled = store.enabled
      recording = store.recording
      clips = try store.clips()
      failed = false
    } catch {
      failed = true
    }
  }

  private func play(_ id: String) {
    stop()
    update { store in
      let audio = try AVAudioPlayer(data: store.recover(id))
      guard audio.play() else { throw CocoaError(.fileReadUnknown) }
      player = audio
      playing = id
      Task { @MainActor in
        while !Task.isCancelled && player === audio && audio.isPlaying {
          try? await Task.sleep(for: .milliseconds(250))
        }
        if player === audio { stop() }
      }
    }
  }
}
