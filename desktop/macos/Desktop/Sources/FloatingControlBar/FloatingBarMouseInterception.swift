import AppKit
import Combine

enum FloatingBarMouseInterceptionPolicy {
  static func shouldIgnoreMouseEvents(
    mouseLocation: NSPoint,
    windowFrame: NSRect,
    isVisible: Bool,
    acceptsMouseHit: (NSPoint) -> Bool
  ) -> Bool {
    guard isVisible else { return true }
    guard windowFrame.contains(mouseLocation) else { return false }
    let local = NSPoint(
      x: mouseLocation.x - windowFrame.minX,
      y: mouseLocation.y - windowFrame.minY)
    return !acceptsMouseHit(local)
  }
}

@MainActor
final class FloatingBarMouseInterceptionReconciler {
  private nonisolated(unsafe) var monitors: [Any] = []
  private var cancellables = Set<AnyCancellable>()
  let poll: PointerInterceptionPoll

  init(state: FloatingControlBarState, reconcile: @escaping @MainActor @Sendable () -> Void) {
    poll = PointerInterceptionPoll(reconcile: reconcile)
    let scheduleReconciliation: @Sendable () -> Void = {
      DispatchQueue.main.async { reconcile() }
    }
    if let global = NSEvent.addGlobalMonitorForEvents(
      matching: [.mouseMoved, .leftMouseDragged],
      handler: { _ in scheduleReconciliation() })
    {
      monitors.append(global)
    }
    if let local = NSEvent.addLocalMonitorForEvents(
      matching: [.mouseMoved],
      handler: { event in
        scheduleReconciliation()
        return event
      })
    {
      monitors.append(local)
    }

    let ownershipPublishers: [AnyPublisher<Void, Never>] = [
      state.$showingAIConversation.map { _ in () }.eraseToAnyPublisher(),
      state.$showingAIResponse.map { _ in () }.eraseToAnyPublisher(),
      state.$currentNotification.map { _ in () }.eraseToAnyPublisher(),
      state.$inputViewHeight.map { _ in () }.eraseToAnyPublisher(),
      state.$notchHoverMenuOpen.map { _ in () }.eraseToAnyPublisher(),
    ]
    Publishers.MergeMany(ownershipPublishers)
      .sink { scheduleReconciliation() }
      .store(in: &cancellables)
  }

  deinit {
    monitors.forEach(NSEvent.removeMonitor)
  }
}

extension FloatingControlBarWindow {
  func syncMouseInterception(mouseLocation: NSPoint = NSEvent.mouseLocation) {
    mouseInterceptionReconciler?.poll.update(isActive: isVisible, pointer: mouseLocation)
    let shouldIgnore = FloatingBarMouseInterceptionPolicy.shouldIgnoreMouseEvents(
      mouseLocation: mouseLocation,
      windowFrame: frame,
      isVisible: isVisible,
      acceptsMouseHit: acceptsMouseHit(inContentPoint:))
    if ignoresMouseEvents != shouldIgnore {
      ignoresMouseEvents = shouldIgnore
    }
  }

  func installMouseInterceptionSync() {
    mouseInterceptionReconciler = FloatingBarMouseInterceptionReconciler(
      state: state,
      reconcile: { [weak self] in self?.syncMouseInterception() })
    syncMouseInterception()
  }
}
