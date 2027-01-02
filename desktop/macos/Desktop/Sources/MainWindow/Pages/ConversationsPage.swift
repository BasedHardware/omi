import Combine
import OmiTheme
import SwiftUI

/// Applies the list query's refinements to remote text-search results.
///
/// The search endpoint only accepts text, so search results must pass through
/// this same local predicate as the list's cached/server rows. Keeping the
/// predicate pure also means a filter change immediately updates an already
/// visible search without starting a second request.
enum ConversationSearchResultFilter {
  static func apply(
    _ conversations: [ServerConversation],
    starredOnly: Bool,
    date: Date?,
    folderId: String?,
    includeDiscarded: Bool = false,
    calendar: Calendar = .current
  ) -> [ServerConversation] {
    let dateRange: (start: Date, end: Date)? = date.flatMap { selectedDate in
      let start = calendar.startOfDay(for: selectedDate)
      guard let end = calendar.date(byAdding: .day, value: 1, to: start) else { return nil }
      return (start: start, end: end)
    }

    return conversations.filter { conversation in
      if conversation.status == .inProgress || conversation.deleted || (!includeDiscarded && conversation.discarded) {
        return false
      }
      if starredOnly && !conversation.starred { return false }
      if let folderId, conversation.folderId != folderId { return false }
      if let dateRange {
        let conversationDate = conversation.startedAt ?? conversation.createdAt
        guard conversationDate >= dateRange.start && conversationDate < dateRange.end else {
          return false
        }
      }
      return true
    }
  }
}

// MARK: - Conversations Page

struct ConversationsPage: View {
  @ObservedObject var appState: AppState
  @ObservedObject private var failurePlacement = HomeFailurePlacementStore.shared
  @ObservedObject private var placementAuth = AuthState.shared
  @Binding var selectedConversation: ServerConversation?
  @State private var userOpenedID: String?
  @StateObject var liveRecording = LiveRecordingPreview()
  @State private var windowVisible = false
  var brainDestination: MemoryHubDestination? = nil
  var onSelectBrainDestination: ((MemoryHubDestination) -> Void)? = nil
  /// Where the open detail was opened from. Back returns there and names it.
  var detailOrigin: MemoryHubDestination? = nil
  var initialCaptureMomentTimestamp: TimeInterval? = nil
  var onCaptureFocusResolved: ((Bool) -> Void)? = nil
  var onDiscussInChat: ((ServerConversation) -> Void)? = nil
  var onOpenLinkedTask: ((String) -> Void)? = nil
  @ObservedObject private var automation = ConversationDetailAutomationState.shared
  @AppStorage(DefaultsKey.meetingMemoryBriefsEnabled.rawValue) private var meetingMemoryBriefsEnabled = false
  @AppStorage(DefaultsKey.meetingMemoryBriefDismissedKey.rawValue) private var dismissedMeetingBriefKey = ""
  @State private var meetingBrief: MeetingMemoryBrief?
  @State private var meetingBriefOwner: RuntimeOwnerAuthorizationSnapshot?
  @State private var meetingBriefLoadGeneration = 0

  /// When true, renders without internal ScrollViews (for embedding in an outer ScrollView)
  var embedded: Bool = false

  // Compact view mode - persisted preference
  @AppStorage("conversationsCompactView") private var isCompactView = true

  // Listening mode — used only to decide whether the manual "Start Recording"
  // action is meaningful in the page's overflow menu.
  @AppStorage(AssistantSettings.audioRecordingModeDefaultsKey) private var audioRecordingModeRaw =
    AssistantSettings.AudioRecordingMode.onlyMeetings.rawValue
  private var audioRecordingMode: AssistantSettings.AudioRecordingMode {
    CaptureListeningLogic.audioRecordingMode(raw: audioRecordingModeRaw)
  }

  // Search state
  @State private var searchQuery: String = ""
  @State private var searchResults: [ServerConversation] = []
  @State private var isSearching: Bool = false
  @State private var searchError: String? = nil
  @StateObject private var searchCoordinator = DebouncedSearchCoordinator()
  @StateObject private var rowPrompts = ConversationRowPrompts()

  // Date picker state
  @State private var showDatePicker: Bool = false

  // Folder management state
  @State private var showCreateFolderSheet: Bool = false
  @State private var editingFolder: Folder? = nil
  @State private var deletingFolder: Folder? = nil

  // Filter loading states (to show loading on the clicked button)
  @State private var isFilteringStarred: Bool = false
  @State private var isFilteringDate: Bool = false

  // Multi-select state for merging
  @State private var isMultiSelectMode: Bool = false
  @State private var selectedConversationIds: Set<String> = []
  @State private var showMergeConfirmation: Bool = false
  @State private var isMerging: Bool = false
  @State private var mergeError: String? = nil

  // Full-screen live transcript overlay
  @State private var isLiveTranscriptExpanded: Bool = false

  /// Whether a refreshed list row should replace the open detail's row value.
  ///
  /// Every list publish lands here, including background refreshes that
  /// replaced the row struct without changing anything the detail renders.
  /// Re-assigning unconditionally re-inits the detail and — whenever the row's
  /// `updatedAt` moved — restarted its load task mid-read, dropping the loaded
  /// summary and re-laying-out the seed row underneath the reader
  /// (FC-selection-overlay-layout-loop class). The detail request identity is
  /// the single definition of "the detail must see this": replace only when it
  /// moved.
  static func shouldReplaceSelectedConversation(
    _ current: ServerConversation,
    with refreshed: ServerConversation
  ) -> Bool {
    ConversationDetailRequestToken(conversation: refreshed)
      != ConversationDetailRequestToken(conversation: current)
  }

  /// Whether a restore should re-run the active text search rather than patch
  /// the restored row in place.
  ///
  /// Restoring a discarded conversation can reprocess its summary/title, so
  /// patching the row's fields without revalidating the query can leave a row
  /// that no longer matches stuck in the result list until the next search.
  /// A local substring check can't stand in for the server's match semantics,
  /// so this only decides *whether* to re-ask the server, never what matches.
  static func shouldRefreshSearchAfterRestore(
    searchResults: [ServerConversation],
    searchQuery: String,
    restoredId: String
  ) -> Bool {
    guard !searchQuery.isEmpty else { return false }
    return searchResults.contains(where: { $0.id == restoredId })
  }

  var body: some View {
    let selection = mergeSelection
    pageSurface
      .task(id: placementAuth.userId) {
        let owner = placementAuth.userId
        await failurePlacement.refresh()
        failurePlacement.remember(appState.conversations, for: owner)
      }
      .onReceive(appState.$conversations) { rows in
        liveRecording.observe(rows)
        failurePlacement.remember(rows, for: placementAuth.userId)
      }
      .onReceive(NotificationCenter.default.publisher(for: .runtimeOwnerDidChange)) { _ in
        liveRecording.reset()
        failurePlacement.reset()
        Task { await failurePlacement.refresh() }
      }
      .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
        Task { await failurePlacement.refresh() }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
      .glassContent()
      .conversationRowPrompts(rowPrompts, appState: appState)
      .shellConfirmation(
        isPresented: $showMergeConfirmation,
        title: "Merge \(selection.mergeableSelectedIds.count) Conversations?",
        message: "They become one conversation and the originals are deleted. This can't be undone.",
        confirmTitle: "Merge"
      ) {
        Task { await performMerge(confirmedIds: selection.mergeableSelectedIds) }
      }
      .onChange(of: selection.mergeableSelectedIds) { _, _ in
        // A refresh can change the target even when the count stays the same.
        if showMergeConfirmation { showMergeConfirmation = false }
      }
      // Esc on the list peels its own layers — selection mode, then the search — before the shell
      // gets it. The open detail handles its own Esc.
      .onEscapeKey(priority: .content) {
        guard selectedConversation == nil else { return false }
        if isMultiSelectMode {
          exitMultiSelect()
          return true
        }
        if !searchQuery.isEmpty {
          searchQuery = ""
          return true
        }
        return false
      }
      .onChange(of: mergeError) { _, error in
        guard let error else { return }
        OmiToastCenter.shared.notice(error, systemImage: "exclamationmark.triangle")
        mergeError = nil
      }
      .onAppear {
        if let pendingSearch = SiriPendingConversationSearch.take() {
          searchQuery = pendingSearch
        }
        // Load conversations when view appears
        if appState.conversations.isEmpty {
          Task {
            await appState.loadConversations()
          }
        } else {
          // Already loaded, notify sidebar to clear loading indicator
          NotificationCenter.default.post(name: .conversationsPageDidLoad, object: nil)
        }
        // Load folders
        if appState.folders.isEmpty {
          Task {
            await appState.loadFolders()
          }
        }
        consumePendingAutomationOpenConversation()
      }
      .task(id: meetingMemoryBriefsEnabled) {
        await refreshMeetingBrief()
      }
      .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
        Task { await refreshMeetingBrief() }
      }
      .onReceive(Timer.publish(every: 300, on: .main, in: .common).autoconnect()) { _ in
        Task { await refreshMeetingBrief() }
      }
      .onReceive(automation.$pendingOpenRequest.compactMap { $0 }) { _ in
        consumePendingAutomationOpenConversation()
      }
      .onReceive(NotificationCenter.default.publisher(for: .desktopAutomationOpenConversationRequested)) {
        _ in
        consumePendingAutomationOpenConversation()
      }
      .onReceive(
        NotificationCenter.default.publisher(for: .desktopAutomationSetConversationsSearchRequested)
      ) { notification in
        searchQuery =
          SiriPendingConversationSearch.take()
          ?? (notification.userInfo?["query"] as? String) ?? ""
      }
      // Owner fencing: an in-place account switch posts only .runtimeOwnerDidChange;
      // this page's local state (active search results, multi-select/merge state,
      // folder sheets) otherwise keeps rendering the previous account's rows even
      // after AppState and the repository reset.
      .onReceive(NotificationCenter.default.publisher(for: .runtimeOwnerDidChange)) { _ in
        SiriPendingConversationSearch.clear()
        userOpenedID = nil
        selectedConversation = nil
        searchQuery = ""
        searchResults = []
        isSearching = false
        searchError = nil
        showDatePicker = false
        showCreateFolderSheet = false
        editingFolder = nil
        deletingFolder = nil
        isFilteringStarred = false
        isFilteringDate = false
        isMultiSelectMode = false
        selectedConversationIds = []
        showMergeConfirmation = false
        isMerging = false
        mergeError = nil
        isLiveTranscriptExpanded = false
        meetingBriefLoadGeneration += 1
        meetingBrief = nil
        meetingBriefOwner = nil
      }
      .onReceive(appState.$conversations) { conversations in
        guard let selectedConversation,
          let refreshed = conversations.first(where: { $0.id == selectedConversation.id })
        else { return }
        guard Self.shouldReplaceSelectedConversation(selectedConversation, with: refreshed) else { return }
        self.selectedConversation = refreshed
      }
      .onReceive(appState.conversationRestored) { restored in
        guard
          Self.shouldRefreshSearchAfterRestore(
            searchResults: searchResults, searchQuery: searchQuery, restoredId: restored.id)
        else { return }
        searchResults = []
        performSearch(query: searchQuery)
      }
      .onReceive(appState.conversationChanged) { change in
        if change.deleted {
          searchResults.removeAll { $0.id == change.id }
        } else if searchResults.contains(where: { $0.id == change.id }) {
          Task { await refreshSearchResults() }
        }
      }
      .dismissableSheet(isPresented: $showCreateFolderSheet) {
        FolderFormSheet(folder: nil, onDismiss: { showCreateFolderSheet = false })
          .environmentObject(appState)
          .frame(width: 380)
      }
      .dismissableSheet(item: $editingFolder) { folder in
        FolderFormSheet(folder: folder, onDismiss: { editingFolder = nil })
          .environmentObject(appState)
          .frame(width: 380)
      }
      .dismissableSheet(item: $deletingFolder) { folder in
        DeleteFolderSheet(folder: folder, onDismiss: { deletingFolder = nil })
          .environmentObject(appState)
          .frame(width: 380)
      }
  }

  @ViewBuilder
  private var pageSurface: some View {
    if let brainDestination, let onSelectBrainDestination {
      BrainSectionPageLayout(
        selected: brainDestination,
        onSelect: onSelectBrainDestination,
        showsSearch: selectedConversation == nil,
        onReselect: returnToList,
        search: {
          QuerySearchBar(
            text: $searchQuery,
            accessibilityID: "conversations-search-field",
            placeholder: "Search conversations",
            searchSurface: .conversations
          )
          .onChange(of: searchQuery) { _, newValue in
            submitSearch(newValue)
          }
        },
        content: { pageContent }
      )
    } else {
      pageContent
    }
  }

  @ViewBuilder
  private var pageContent: some View {
    if let selected = selectedConversation {
      // Detail view for selected conversation
      ConversationDetailView(
        conversation: selected,
        onBack: closeDetail,
        backTitle: detailBackTitle,
        folders: appState.folders,
        onMoveToFolder: { conversationId, folderId in
          await appState.moveConversationToFolder(conversationId, folderId: folderId)
        },
        onDelete: {
          // Cascade is owned by ConversationDetailView; refresh list after dismiss.
          Task {
            await appState.refreshConversations()
          }
        },
        onTitleUpdated: { _ in
          // Refresh to get updated data if conversation still exists
          if appState.conversations.contains(where: { $0.id == selected.id }) {
            Task {
              await appState.refreshConversations()
            }
          }
        },
        userOpen: userOpenedID == selected.id,
        initialCaptureMomentTimestamp: initialCaptureMomentTimestamp,
        onCaptureFocusResolved: onCaptureFocusResolved,
        onDiscussInChat: selected.source == .omi ? { onDiscussInChat?(selected) } : nil,
        onOpenLinkedTask: onOpenLinkedTask,
        onOpenConversation: openFromUserAction,
        onCaptureGroupChanged: {
          // The list refresh is AppState's; an open search holds its own results.
          if !searchQuery.isEmpty { performSearch(query: searchQuery) }
        }
      )
    } else {
      // Main view with recording header and conversation list
      mainConversationsView
    }
  }

  private var returnsToOrigin: Bool {
    guard let detailOrigin else { return false }
    return detailOrigin != .conversations && onSelectBrainDestination != nil
  }

  private var detailBackTitle: String {
    returnsToOrigin ? (detailOrigin?.title ?? "Conversations") : "Conversations"
  }

  private func openFromUserAction(_ row: ServerConversation) {
    userOpenedID = row.id
    selectedConversation = row
  }

  /// Back from the detail: to the page it was opened from, else to the list.
  private func closeDetail() {
    userOpenedID = nil
    selectedConversation = nil
    if returnsToOrigin, let detailOrigin {
      onSelectBrainDestination?(detailOrigin)
    }
  }

  /// Re-clicking the Conversations chip: close any open detail, then clear the search.
  private func returnToList() {
    if selectedConversation != nil {
      userOpenedID = nil
      selectedConversation = nil
    } else if !searchQuery.isEmpty {
      searchQuery = ""
    }
  }

  private func consumePendingAutomationOpenConversation() {
    guard let request = ConversationDetailAutomationState.shared.takePendingOpenRequest() else { return }
    handleAutomationOpenConversation(conversationId: request.conversationId)
  }

  private func handleAutomationOpenConversation(conversationId: String) {

    func present(_ conversation: ServerConversation) {
      userOpenedID = nil
      selectedConversation = conversation
    }

    if let conversation = appState.conversations.first(where: { $0.id == conversationId }) {
      present(conversation)
      return
    }

    if let conversation = searchResults.first(where: { $0.id == conversationId }) {
      present(conversation)
      return
    }

    Task {
      await appState.refreshConversations()
      await MainActor.run {
        guard let conversation = appState.conversations.first(where: { $0.id == conversationId }) else {
          log("Desktop automation: conversation \(conversationId) not found")
          return
        }
        present(conversation)
      }
    }
  }
  // MARK: - Main View with Recording Header + List

  private var mainConversationsView: some View {
    Group {
      if isLiveTranscriptExpanded && appState.isLiveCapturing {
        ConversationsLiveTranscriptFullScreen(
          onCollapse: {
            OmiMotion.withGated(.easeInOut(duration: 0.2)) {
              isLiveTranscriptExpanded = false
            }
          }
        )
        .transition(.opacity)
      } else {
        conversationsListLayout
      }
    }
    // Collapse if capture pauses (meeting ends) or the session stops while expanded.
    .onChange(of: appState.isLiveCapturing) { _, isLive in
      if !isLive {
        isLiveTranscriptExpanded = false
      }
    }
    .onChange(of: appState.showDiscardedConversations) { _, _ in
      searchResults = []
      if !searchQuery.isEmpty { performSearch(query: searchQuery) }
    }
    // A row that becomes hidden behind its event's row must not stay selected for
    // a merge or delete the user can no longer see.
    .onChange(of: collapsedAwayConversationIds) { _, hidden in
      selectedConversationIds.subtract(hidden)
    }
  }

  /// Compact workspace chrome followed by the scrolling live card + list.
  ///
  /// Brain navigation already names this destination, so repeating a large
  /// Conversations title and subtitle only pushes the first useful row down.
  /// Keep the page's refinements and actions pinned in one Activity-density
  /// command row instead.
  private var conversationsListLayout: some View {
    VStack(spacing: 0) {
      conversationQueryToolbar
        .pagePanelToolbarInsets(isBelowNavigation: brainDestination != nil)

      // The whole page below the command row scrolls together. Floating action bars
      // (load-more, merge) stay pinned to the bottom via the ZStack overlay.
      ZStack(alignment: .bottom) {
        scrollingBody
        floatingActionBars
      }
    }
  }

  /// Everything below the fixed header, rendered inside a single scroll so the
  /// live transcript, search bar, filters and conversation list all scroll
  /// together. When `embedded`, the parent owns the scroll and this renders bare.
  @ViewBuilder private var scrollingBody: some View {
    let content = VStack(spacing: 0) {
      // Live transcript while actually capturing. Only Meetings keeps a session
      // armed with the mic paused (`isAwaitingMeeting`); that is not Live.
      if appState.isLiveCapturing {
        ConversationsLiveTranscript(
          onExpand: {
            OmiMotion.withGated(.easeInOut(duration: 0.2)) {
              isLiveTranscriptExpanded = true
            }
          }
        )
        .padding(.horizontal, OmiSpacing.xxl)
        .padding(.top, OmiSpacing.md)
        .padding(.bottom, OmiSpacing.md)
        .transition(.opacity)
      } else if appState.isFinalizingCapture {
        // The Live card's slot stays occupied while the capture becomes a
        // row, so the meeting lands in place instead of vanishing and
        // reappearing further down.
        ConversationsSavingCaptureCard()
          .padding(.horizontal, OmiSpacing.xxl)
          .padding(.top, OmiSpacing.md)
          .padding(.bottom, OmiSpacing.md)
          .transition(.opacity)
      }

      if let meetingBrief, meetingMemoryBriefsEnabled, !appState.isLiveCapturing,
        !appState.isFinalizingCapture, searchQuery.isEmpty, !appState.hasActiveConversationFilters,
        !isMultiSelectMode
      {
        TimelineView(.periodic(from: .now, by: 30)) { context in
          if meetingBrief.startsAt > context.date,
            let owner = meetingBriefOwner, RuntimeOwnerIdentity.isAuthorizationCurrent(owner),
            dismissedMeetingBriefKey != meetingBriefDismissalKey(meetingBrief, ownerID: owner.ownerID)
          {
            MeetingMemoryBriefCard(
              brief: meetingBrief,
              onOpenSource: { fact in Task { await openMeetingBriefSource(fact) } },
              onDismiss: {
                dismissedMeetingBriefKey = meetingBriefDismissalKey(meetingBrief, ownerID: owner.ownerID)
              }
            )
            .padding(.horizontal, QueryShellLayout.panelPaddingHorizontal)
            .padding(.top, OmiSpacing.md)
            .padding(.bottom, OmiSpacing.md)
          }
        }
      }

      if searchQuery.isEmpty, !appState.hasActiveConversationFilters, !isMultiSelectMode {
        SignedOutRecordingSection { await appState.refreshConversations() }
          .padding(.horizontal, QueryShellLayout.panelPaddingHorizontal)
      }

      conversationListSection
    }
    .omiAnimation(.easeInOut(duration: 0.25), value: appState.isLiveCapturing)
    .omiAnimation(.easeInOut(duration: 0.25), value: appState.isFinalizingCapture)

    if embedded {
      content
    } else {
      // minHeight = viewport keeps short/empty/loading states filling the
      // window (so their `maxHeight: .infinity` centering still works) while
      // taller content scrolls normally.
      GeometryReader { geo in
        ScrollView {
          content
            // Clear the floating load-more / merge bar so it never covers the last row.
            .padding(.bottom, floatingBarClearance)
            .frame(maxWidth: .infinity, minHeight: geo.size.height, alignment: .top)
        }
        .glassScrollFade()
      }
    }
  }

  private func meetingBriefDismissalKey(_ brief: MeetingMemoryBrief, ownerID: String) -> String {
    "\(ownerID)|\(brief.eventID)|\(brief.startsAt.timeIntervalSince1970)|\(brief.sourceConversationID)"
  }

  @MainActor
  private func refreshMeetingBrief() async {
    meetingBriefLoadGeneration += 1
    let generation = meetingBriefLoadGeneration
    guard meetingMemoryBriefsEnabled,
      let owner = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    else {
      meetingBrief = nil
      meetingBriefOwner = nil
      return
    }

    let now = Date()
    let events = await SystemCalendarMeetingContextService.shared.upcomingAuthorizedEvents(
      now: now, horizon: MeetingMemoryBriefComposer.leadWindow)
    guard generation == meetingBriefLoadGeneration, RuntimeOwnerIdentity.isAuthorizationCurrent(owner),
      !events.isEmpty
    else {
      if generation == meetingBriefLoadGeneration {
        meetingBrief = nil
        meetingBriefOwner = nil
      }
      return
    }

    do {
      let conversations = try await APIClient.shared.getConversations(
        limit: 100, statuses: [.completed],
        startDate: now.addingTimeInterval(-MeetingMemoryBriefComposer.lookback), endDate: now,
        authorizationSnapshot: owner)
      guard generation == meetingBriefLoadGeneration,
        RuntimeOwnerIdentity.isAuthorizationCurrent(owner), meetingMemoryBriefsEnabled
      else { return }
      meetingBrief = MeetingMemoryBriefComposer.compose(events: events, conversations: conversations, now: now)
      meetingBriefOwner = meetingBrief == nil ? nil : owner
    } catch {
      // This is optional context, not a reason to interrupt the user or block Conversations.
      guard generation == meetingBriefLoadGeneration else { return }
      log("Meeting brief unavailable: \(type(of: error))")
    }
  }

  @MainActor
  private func openMeetingBriefSource(_ fact: MeetingMemoryBriefFact) async {
    let conversationID = fact.sourceConversationID
    guard let owner = meetingBriefOwner, RuntimeOwnerIdentity.isAuthorizationCurrent(owner),
      meetingBrief?.sourceConversationID == conversationID, !fact.sourceSegmentIDs.isEmpty
    else { return }
    do {
      let conversation = try await APIClient.shared.getConversation(
        id: conversationID, authorizationSnapshot: owner)
      guard RuntimeOwnerIdentity.isAuthorizationCurrent(owner), !conversation.isLocked,
        !conversation.discarded && !conversation.deleted
      else { return }
      automation.prepareCitationFocus(
        conversationId: conversationID, transcriptSegmentIds: fact.sourceSegmentIDs)
      openFromUserAction(conversation)
    } catch {
      guard RuntimeOwnerIdentity.isAuthorizationCurrent(owner) else { return }
      OmiToastCenter.shared.notice(
        "Couldn't open the source conversation. Try again from Conversations.",
        systemImage: "exclamationmark.triangle")
    }
  }

  private var floatingBarClearance: CGFloat {
    let showsLoadMore = searchQuery.isEmpty && appState.canLoadMoreConversations
    return showsLoadMore || mergeSelection.showsActionBar ? 34 + OmiSpacing.lg * 2 : 0
  }

  /// Bottom-pinned floating controls that overlay the scroll (they must not
  /// scroll with the content). Load-more only applies to the main list; the
  /// merge bar applies to both list and search results.
  @ViewBuilder private var floatingActionBars: some View {
    if !embedded {
      let selection = mergeSelection
      if searchQuery.isEmpty && appState.canLoadMoreConversations && !selection.showsActionBar {
        Button {
          Task {
            await appState.loadMoreConversations()
          }
        } label: {
          Text("Load older conversations")
            .scaledFont(size: OmiType.caption, weight: .medium)
            .foregroundColor(Ink.primary)
            .padding(.horizontal, OmiSpacing.lg)
            .frame(height: 34)
            .glassFloatingBar(cornerRadius: 17)
        }
        .buttonStyle(.plain)
        .padding(.bottom, OmiSpacing.lg)
        .accessibilityIdentifier("conversations-load-more")
      }

      if selection.showsActionBar {
        mergeActionBar(selection)
          .transition(.move(edge: .bottom).combined(with: .opacity))
      }
    }
  }

  private var homeConversations: [ServerConversation] {
    ConversationFailurePlacement.home(
      appState.conversations.filter { $0.status != .inProgress },
      confirmed: failurePlacement.enabled, stillWorking: failurePlacement.stillWorking)
  }

  private var showsPreview: Bool {
    searchQuery.isEmpty && !appState.hasActiveConversationFilters && !isMultiSelectMode
  }

  private var previewSession: RuntimeOwnerAuthorizationSnapshot? {
    guard showsPreview, windowVisible, placementAuth.isSignedIn else { return nil }
    return RuntimeOwnerIdentity.captureAuthorizationSnapshot()
  }

  private func updateVisibility() {
    let window = ShellSummon.shellWindow()
    windowVisible =
      window?.isVisible == true && window?.isMiniaturized == false
      && window?.occlusionState.contains(.visible) == true && !NSApp.isHidden
  }

  private func pollPreview() async {
    guard let session = previewSession else { return }
    while !Task.isCancelled && previewSession == session {
      await liveRecording.refresh(for: session) {
        // /live itself registers capture capability, even for an ordinary GET.
        try await APIClient.shared.get(
          "v1/conversations/live/preview", includeBYOK: false, authorizationSnapshot: session)
      } refreshList: {
        await appState.refreshConversations()
      }
      // The list may already have received this ID before the first preview answered.
      guard !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
      liveRecording.observe(appState.conversations)
      do { try await Task.sleep(for: .seconds(60)) } catch { return }
    }
  }

  private var listRows: [ServerConversation] {
    guard showsPreview else { return homeConversations }
    return liveRecording.rows(
      over: homeConversations, capturing: appState.isLiveCapturing,
      localIDs: [
        appState.currentBackendConversationId, appState.pendingBackendConversationId,
        appState.currentClientConversationId,
      ]
      .compactMap { $0 }.filter { !$0.isEmpty },
      finalizing: appState.isFinalizingCapture)
  }

  /// Match the list's search branch, including the states that replace old hits with a message.
  private var selectionRows: [ServerConversation] {
    guard DebouncedSearchCoordinator.isActive(searchQuery) else { return homeConversations }
    return isSearching || searchError != nil ? [] : visibleSearchResults
  }

  /// Loaded rows hidden behind their capture group's representative.
  private var collapsedAwayConversationIds: Set<String> {
    let rows = selectionRows
    return Set(rows.map(\.id)).subtracting(CaptureGroupPresentation.collapse(rows).map(\.id))
  }

  private var displayedConversationIds: [String] {
    CaptureGroupPresentation.collapse(selectionRows).map(\.id)
  }

  private var mergeSelection: ConversationMergeSelection {
    let current = isMultiSelectMode ? selectedConversationIds : []
    return ConversationMergeSelection(
      displayedIds: current.isEmpty ? [] : displayedConversationIds, current: current, isMerging: isMerging)
  }

  /// Search is text-only at the API boundary. Apply the same local refinements
  /// to the returned rows so search and list queries have identical AND
  /// semantics without inventing a second backend endpoint.
  private var visibleSearchResults: [ServerConversation] {
    ConversationFailurePlacement.home(
      ConversationSearchResultFilter.apply(
        searchResults,
        starredOnly: appState.showStarredOnly,
        date: appState.selectedDateFilter,
        folderId: appState.selectedFolderId,
        includeDiscarded: appState.showDiscardedConversations
      ), confirmed: failurePlacement.enabled, stillWorking: failurePlacement.stillWorking)
  }

  /// Entry point for the multi-select / merge feature. Without this the whole
  /// merge UI (checkboxes, action bar, Merge button) was permanently unreachable
  /// because `isMultiSelectMode` was never set true anywhere.
  private var selectModeButton: some View {
    Button {
      if isMultiSelectMode {
        exitMultiSelect()
      } else {
        OmiMotion.withGated(.easeInOut(duration: 0.2)) { isMultiSelectMode = true }
      }
    } label: {
      HStack(spacing: OmiSpacing.xs) {
        Image(systemName: isMultiSelectMode ? "checkmark.circle" : "checkmark.circle.badge.questionmark")
          .scaledFont(size: OmiType.caption)
        Text(isMultiSelectMode ? "Done" : "Select")
          .scaledFont(size: OmiType.body, weight: .medium)
      }
      .foregroundColor(isMultiSelectMode ? Ink.primary : Ink.secondary)
      .padding(.horizontal, OmiSpacing.md)
      .padding(.vertical, OmiSpacing.sm)
      .glassChip(isActive: isMultiSelectMode)
    }
    .buttonStyle(.plain)
    .help(isMultiSelectMode ? "Exit selection (Esc)" : "Select conversations to merge")
    .accessibilityIdentifier("conversations-select-toggle")
  }

  private func exitMultiSelect() {
    OmiMotion.withGated(.easeInOut(duration: 0.2)) {
      isMultiSelectMode = false
      selectedConversationIds.removeAll()
      showMergeConfirmation = false
    }
  }

  // MARK: - Conversation List Section

  private var conversationListSection: some View {
    VStack(spacing: 0) {
      // Search stays in the shared top search surface on Brain pages. The
      // local search is retained for the standalone conversations surface.
      if brainDestination == nil {
        OmiSearchField(
          placeholder: "Search conversations",
          text: $searchQuery,
          isLoading: isSearching,
          searchSurface: .conversations
        )
        .onChange(of: searchQuery) { _, newValue in submitSearch(newValue) }
        .padding(.horizontal, QueryShellLayout.panelPaddingHorizontal)
        .padding(.bottom, OmiSpacing.sm)
      }

      // List - show search results or regular conversations. Both render
      // embedded (no inner ScrollView); the page's outer ScrollView (see
      // `scrollingBody`) owns scrolling so the whole page scrolls together.
      // Floating load-more / merge bars live in `floatingActionBars`.
      if DebouncedSearchCoordinator.isActive(searchQuery) {
        // Search results view
        searchResultsView
      } else {
        // A successful filtered request with no rows is different from an
        // account with no conversations. Keep the recovery action beside the
        // state that caused the empty result instead of suggesting recording.
        if failurePlacement.enabled && !appState.conversations.isEmpty && listRows.isEmpty
          && !appState.isLoadingConversations && appState.conversationsError == nil
        {
          HomeFailuresMovedState { onSelectBrainDestination?(.activity) }
        } else if appState.hasActiveConversationFilters && !appState.isLoadingConversations
          && appState.conversationsError == nil && appState.conversations.isEmpty
        {
          filteredConversationsEmptyView
        } else {
          ConversationListView(
            conversations: listRows,
            isLoading: appState.isLoadingConversations,
            error: appState.conversationsError,
            folders: appState.folders,
            isCompactView: isCompactView,
            onSelect: { conversation in
              AnalyticsManager.shared.memoryListItemClicked(conversationId: conversation.id)
              openFromUserAction(conversation)
            },
            onRefresh: {
              Task {
                await appState.refreshConversations()
              }
            },
            onMoveToFolder: { conversationId, folderId in
              await appState.moveConversationToFolder(conversationId, folderId: folderId)
            },
            isMultiSelectMode: isMultiSelectMode,
            selectedIds: selectedConversationIds,
            onToggleSelection: { conversationId in
              if selectedConversationIds.contains(conversationId) {
                selectedConversationIds.remove(conversationId)
              } else {
                selectedConversationIds.insert(conversationId)
              }
            },
            embedded: true,
            appState: appState
          )
        }
      }
    }
    .onAppear { updateVisibility() }
    .onReceive(NotificationCenter.default.publisher(for: NSWindow.didChangeOcclusionStateNotification)) { _ in
      updateVisibility()
    }
    .task(id: previewSession) { await pollPreview() }
  }

  // MARK: - Search Results View

  private var searchResultsView: some View {
    Group {
      if isSearching {
        VStack(spacing: OmiSpacing.md) {
          ProgressView()
          Text("Searching…")
            .scaledFont(size: OmiType.body)
            .foregroundColor(Ink.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
      } else if searchError != nil {
        VStack(spacing: OmiSpacing.md) {
          Image(systemName: "exclamationmark.triangle")
            .scaledFont(size: 32)
            .foregroundColor(Ink.secondary)
          Text("Couldn't search conversations. Check your connection and try again.")
            .scaledFont(size: OmiType.body)
            .foregroundColor(Ink.secondary)
            .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding()
      } else if visibleSearchResults.isEmpty {
        VStack(spacing: OmiSpacing.md) {
          Image(systemName: "magnifyingglass")
            .scaledFont(size: 32)
            .foregroundColor(Ink.secondary)
          Text("No search results")
            .scaledFont(size: OmiType.heading, weight: .semibold)
            .foregroundColor(Ink.secondary)
          Text(
            appState.hasActiveConversationFilters
              ? "Nothing matches \(quotedSearchQuery) with your active filters."
              : "Nothing matches \(quotedSearchQuery). Try a different term."
          )
          .scaledFont(size: OmiType.body)
          .foregroundColor(Ink.secondary)
          .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
      } else {
        // Renders bare — the page's outer ScrollView owns scrolling and the
        // merge bar floats via `floatingActionBars`.
        searchResultsContent
      }
    }
  }

  @ViewBuilder
  private var searchResultsContent: some View {
    LazyVStack(spacing: OmiSpacing.sm) {
      ForEach(CaptureGroupPresentation.collapse(visibleSearchResults)) { conversation in
        ConversationRowView(
          conversation: conversation,
          onTap: {
            AnalyticsManager.shared.memoryListItemClicked(conversationId: conversation.id)
            SearchAnalytics.resultOpened(
              surface: .conversations,
              resultIndex: visibleSearchResults.firstIndex(where: { $0.id == conversation.id }),
              searchIsActive: true
            )
            openFromUserAction(conversation)
          },
          folders: appState.folders,
          onMoveToFolder: { conversationId, folderId in
            await appState.moveConversationToFolder(conversationId, folderId: folderId)
          },
          isCompactView: isCompactView,
          showsFullTimestamp: true,
          isMultiSelectMode: isMultiSelectMode,
          isSelected: selectedConversationIds.contains(conversation.id),
          onToggleSelection: {
            if selectedConversationIds.contains(conversation.id) {
              selectedConversationIds.remove(conversation.id)
            } else {
              selectedConversationIds.insert(conversation.id)
            }
          },
          appState: appState
        )
      }
    }
    .padding(.horizontal, PagePanelVerticalRhythm.horizontalPadding)
    .padding(.top, PagePanelVerticalRhythm.contentGap)
    .padding(.bottom, mergeSelection.showsActionBar ? 80 : OmiSpacing.lg)
  }

  // MARK: - Search

  private func submitSearch(_ query: String) {
    searchCoordinator.submit(query) { submittedQuery in
      performSearch(query: submittedQuery)
    }
  }

  /// Re-reads the rows on screen after one of them changed, without the loading state.
  private func refreshSearchResults() async {
    let query = searchQuery
    // A search already on its way owns the list; starting another would cancel it.
    guard !query.isEmpty, !isSearching,
      let refreshed = try? await appState.searchConversations(query),
      query == searchQuery
    else { return }
    searchResults = refreshed
  }

  private func performSearch(query: String) {
    guard !query.isEmpty else {
      appState.cancelConversationSearch()
      searchResults = []
      searchError = nil
      isSearching = false
      return
    }

    isSearching = true
    searchError = nil
    log("Search: Starting search")
    let searchOwner = AuthState.shared.userId

    Task {
      do {
        let result = try await appState.searchConversations(query)
        log("Search: Found \(result.count) results")
        searchResults = result
        failurePlacement.remember(result, for: searchOwner)
        isSearching = false
        SearchAnalytics.queryEntered(surface: .conversations, query: query, resultsCount: result.count)
      } catch is CancellationError {
        // A newer query owns the search UI now.
      } catch {
        logError("Search: Failed", error: error)
        searchError = UserFacingErrorPresentation.message(for: error, while: .conversationSearch)
        searchResults = []
        isSearching = false
        SearchAnalytics.queryEntered(surface: .conversations, query: query, resultsCount: 0)
      }
    }
  }

  // MARK: - Query Toolbar

  /// The toolbar makes collection scope and refinements explicit. A folder is
  /// a single Collection dimension; Starred is only a refinement, so it cannot
  /// appear as a second, competing tab.
  private var conversationQueryToolbar: some View {
    PageQueryToolbar(
      refinement: {
        conversationFiltersMenu
      },
      activeFilters: {
        ActivePageFilterStrip(
          filters: activeConversationFilters,
          onClearAll: { Task { await appState.clearFilters() } }
        )
      },
      actions: {
        if isMultiSelectMode {
          selectModeButton
        } else if !appState.conversations.isEmpty
          || (!appState.isTranscribing && audioRecordingMode == .always)
        {
          conversationMoreMenu
        }
      }
    )
  }

  private var conversationFiltersMenu: some View {
    Menu {
      Section("Collection") {
        Button {
          Task { await appState.setFolderFilter(nil) }
        } label: {
          HStack {
            Label("All collections", systemImage: "tray.2")
            Spacer()
            if appState.selectedFolderId == nil {
              Image(systemName: "checkmark")
            }
          }
        }

        ForEach(appState.folders) { folder in
          Button {
            Task {
              await appState.setFolderFilter(
                appState.selectedFolderId == folder.id ? nil : folder.id
              )
            }
          } label: {
            HStack {
              Text(folder.name)
              Spacer()
              if appState.selectedFolderId == folder.id {
                Image(systemName: "checkmark")
              }
            }
          }
        }
      }

      Section("Refine") {
        Button {
          Task { await appState.toggleDiscardedConversations() }
        } label: {
          Text(appState.showDiscardedConversations ? "Hide Discarded" : "Show Discarded")
        }
        .accessibilityIdentifier("conversations-show-discarded")

        Button {
          Task {
            isFilteringStarred = true
            await appState.toggleStarredFilter()
            isFilteringStarred = false
          }
        } label: {
          Label(
            appState.showStarredOnly ? "Remove Starred filter" : "Starred",
            systemImage: appState.showStarredOnly ? "star.fill" : "star")
        }
        .disabled(isFilteringStarred)

        Button {
          showDatePicker = true
        } label: {
          Label(appState.selectedDateFilter == nil ? "Date…" : "Change date…", systemImage: "calendar")
        }
      }

      Section("Collections") {
        Button {
          showCreateFolderSheet = true
        } label: {
          Label("New collection…", systemImage: "plus")
        }

        if !appState.folders.isEmpty {
          Menu("Manage collections") {
            ForEach(appState.folders) { folder in
              Menu(folder.name) {
                Button("Edit…") { editingFolder = folder }
                Button("Delete…", role: .destructive) { deletingFolder = folder }
              }
            }
          }
        }
      }
    } label: {
      PageQueryControlLabel(
        icon: "line.3.horizontal.decrease",
        dimension: activeConversationFilterCount == 0 ? nil : "Filter",
        value: activeConversationFilterCount == 0
          ? "Filter" : "\(activeConversationFilterCount)",
        isActive: activeConversationFilterCount > 0,
        dimensionSeparator: " ·"
      )
    }
    .menuStyle(.button)
    .buttonStyle(.plain)
    .popover(isPresented: $showDatePicker) {
      datePickerPopover
    }
    .help("Filter conversations by collection, starred status, date, or show discarded")
    .accessibilityIdentifier("conversations-filter-menu")
  }

  private var conversationMoreMenu: some View {
    PageMoreMenu(help: "More conversation actions", accessibilityIdentifier: "conversations-more-actions") {
      if !appState.conversations.isEmpty {
        Button {
          OmiMotion.withGated(.easeInOut(duration: 0.2)) {
            isMultiSelectMode = true
          }
        } label: {
          Label("Select Conversations", systemImage: "checkmark.circle")
        }
      }

      if !appState.isTranscribing && audioRecordingMode == .always {
        Button {
          appState.startTranscription()
        } label: {
          Label("Start Recording", systemImage: "mic.fill")
        }
      }
    }
  }

  private var activeConversationFilters: [PageActiveFilter] {
    var filters: [PageActiveFilter] = []

    if appState.showDiscardedConversations {
      filters.append(
        PageActiveFilter(id: "discarded", title: "Including discarded") {
          Task { await appState.toggleDiscardedConversations() }
        })
    }

    if appState.showStarredOnly {
      filters.append(
        PageActiveFilter(id: "starred", title: "Starred") {
          Task { await appState.toggleStarredFilter() }
        })
    }

    if let date = appState.selectedDateFilter {
      filters.append(
        PageActiveFilter(id: "date", title: formatFilterDate(date)) {
          Task { await appState.setDateFilter(nil) }
        })
    }

    if appState.selectedFolderId != nil {
      filters.append(
        PageActiveFilter(id: "collection", title: selectedCollectionName) {
          Task { await appState.setFolderFilter(nil) }
        })
    }

    return filters
  }

  private var activeConversationFilterCount: Int {
    (appState.showStarredOnly ? 1 : 0)
      + (appState.showDiscardedConversations ? 1 : 0)
      + (appState.selectedDateFilter == nil ? 0 : 1)
      + (appState.selectedFolderId == nil ? 0 : 1)
  }

  private var selectedCollectionName: String {
    guard let selectedFolderId = appState.selectedFolderId else { return "All" }
    return appState.folders.first(where: { $0.id == selectedFolderId })?.name ?? "Selected"
  }

  private var filteredConversationsEmptyView: some View {
    VStack(spacing: OmiSpacing.md) {
      Image(systemName: "line.3.horizontal.decrease.circle")
        .scaledFont(size: 42)
        .foregroundColor(Ink.secondary)

      Text("No matching conversations")
        .scaledFont(size: OmiType.heading, weight: .semibold)
        .foregroundColor(Ink.primary)

      Text("Nothing matches \(activeConversationFilterDescription).")
        .scaledFont(size: OmiType.body)
        .foregroundColor(Ink.secondary)
        .multilineTextAlignment(.center)

      Button {
        Task { await appState.clearFilters() }
      } label: {
        PageQueryActionLabel(icon: "xmark.circle", title: "Clear filters", isPrimary: true)
      }
      .buttonStyle(.plain)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .padding(.horizontal, OmiSpacing.section)
    .padding(.top, PagePanelVerticalRhythm.contentGap)
    .padding(.bottom, PagePanelVerticalRhythm.contentBottomPadding)
    .accessibilityIdentifier("conversations-filtered-empty")
  }

  private var activeConversationFilterDescription: String {
    var filters: [String] = []
    if appState.showStarredOnly { filters.append("Starred") }
    if let date = appState.selectedDateFilter { filters.append("Date: \(formatFilterDate(date))") }
    if appState.selectedFolderId != nil { filters.append("Collection: \(selectedCollectionName)") }
    return filters.joined(separator: " and ")
  }

  private var quotedSearchQuery: String {
    let query = DebouncedSearchCoordinator.normalized(searchQuery)
    return "\u{201c}\(query)\u{201d}"
  }

  private var datePickerPopover: some View {
    VStack(spacing: OmiSpacing.md) {
      DatePicker(
        "Select Date",
        selection: Binding(
          get: { appState.selectedDateFilter ?? Date() },
          set: { newDate in
            showDatePicker = false
            Task {
              isFilteringDate = true
              await appState.setDateFilter(newDate)
              isFilteringDate = false
            }
          }
        ),
        in: ...Date(),
        displayedComponents: .date
      )
      .datePickerStyle(.graphical)
      .labelsHidden()
    }
    .padding()
    .frame(width: 300)
    .background(Ink.surface)
  }

  private func formatFilterDate(_ date: Date) -> String {
    let formatter = DateFormatter()
    formatter.dateFormat = "MMM d"
    return formatter.string(from: date)
  }

  // MARK: - Merge Action Bar

  private func mergeActionBar(_ selection: ConversationMergeSelection) -> some View {
    HStack(spacing: OmiSpacing.lg) {
      // Selection count
      Text("\(selection.mergeableSelectedIds.count) selected")
        .scaledFont(size: OmiType.body, weight: .medium)
        .foregroundColor(Ink.secondary)

      Spacer()

      // Select All / Deselect All — scoped to the CURRENTLY DISPLAYED list
      // (search results when searching, otherwise all conversations), so
      // "Select All" in search mode selects the results the user can see rather
      // than the entire conversation list.
      Button(action: {
        selectedConversationIds = ConversationMergeSelection.toggledSelectAll(
          displayedIds: displayedConversationIds,
          current: selectedConversationIds
        )
      }) {
        Text(
          ConversationMergeSelection.allDisplayedSelected(
            displayedIds: displayedConversationIds,
            current: selectedConversationIds
          ) ? "Deselect All" : "Select All"
        )
        .scaledFont(size: OmiType.caption, weight: .medium)
        .foregroundColor(Ink.secondary)
      }
      .buttonStyle(.plain)

      // Merge button (only enabled when 2+ selected)
      Button(action: {
        showMergeConfirmation = true
      }) {
        HStack(spacing: OmiSpacing.xs) {
          if isMerging {
            ProgressView()
              .scaleEffect(0.5)
              .frame(width: 14, height: 14)
          } else {
            Image(systemName: "arrow.triangle.merge")
              .scaledFont(size: OmiType.caption)
          }
          Text("Merge")
            .scaledFont(size: OmiType.body, weight: .semibold)
        }
        .foregroundColor(
          selection.canMerge ? Ink.surface : Ink.secondary
        )
        .padding(.horizontal, OmiSpacing.lg)
        .padding(.vertical, OmiSpacing.sm)
        .background(
          Capsule()
            .fill(selection.canMerge ? Ink.primary : Ink.rowFillHover)
        )
        .overlay(
          Capsule()
            .strokeBorder(
              selection.canMerge ? Color.clear : Ink.separator, lineWidth: 1)
        )
      }
      .buttonStyle(.plain)
      .disabled(!selection.canMerge)
    }
    .padding(.horizontal, OmiSpacing.lg)
    .padding(.vertical, OmiSpacing.md)
    .glassFloatingBar()
    .padding(.horizontal, OmiSpacing.lg)
    .padding(.bottom, OmiSpacing.lg)
  }

  private func performMerge(confirmedIds: [String]) async {
    guard mergeSelection.canConfirm(confirmedIds) else { return }

    isMerging = true
    mergeError = nil

    do {
      let response = try await APIClient.shared.mergeConversations(ids: confirmedIds)

      log("Merge completed: \(response.message)")

      // Show warning if there was one
      if let warning = response.warning {
        log("Merge warning: \(warning)")
      }

      // Refresh conversations to show the merged one
      await appState.refreshConversations()
      await refreshSearchResults()

      // Exit multi-select mode
      OmiMotion.withGated(.easeInOut(duration: 0.2)) {
        isMultiSelectMode = false
        selectedConversationIds.removeAll()
      }
    } catch {
      logError("Merge failed", error: error)
      mergeError = UserFacingErrorPresentation.message(for: error, while: .conversationMerge)
    }

    isMerging = false
  }

}

// MARK: - Conversation Merge Selection

/// Pure selection logic for the conversation multi-select / merge feature.
/// Kept free of view state so it is unit-testable and so "Select All" is always
/// scoped to the list the user is actually looking at.
struct ConversationMergeSelection {
  let mergeableSelectedIds: [String]
  let canMerge: Bool
  var showsActionBar: Bool { !mergeableSelectedIds.isEmpty }

  init(displayedIds: [String], current: Set<String>, isMerging: Bool = false) {
    // Keep selections from other scopes intact, but count each visible ID only once.
    var remaining = current
    mergeableSelectedIds = displayedIds.filter { remaining.remove($0) != nil }
    canMerge = mergeableSelectedIds.count >= 2 && !isMerging
  }

  func canConfirm(_ ids: [String]) -> Bool {
    canMerge && mergeableSelectedIds == ids
  }

  /// Toggle "select all" over the currently displayed list. If every displayed
  /// id is already selected, deselect just those (leaving any selections from
  /// another view intact); otherwise add all displayed ids to the selection.
  static func toggledSelectAll(displayedIds: [String], current: Set<String>) -> Set<String> {
    let displayed = Set(displayedIds)
    guard !displayed.isEmpty else { return current }
    if displayed.isSubset(of: current) {
      return current.subtracting(displayed)
    }
    return current.union(displayed)
  }

  /// True when every currently displayed id is selected (drives the
  /// "Select All" / "Deselect All" label). False for an empty displayed list.
  static func allDisplayedSelected(displayedIds: [String], current: Set<String>) -> Bool {
    let displayed = Set(displayedIds)
    return !displayed.isEmpty && displayed.isSubset(of: current)
  }
}

// MARK: - Transcript Notes Divider

/// Draggable divider between transcript and notes panels
private struct TranscriptNotesDivider: View {
  @Binding var panelRatio: Double
  let totalWidth: CGFloat
  let minRatio: Double
  let maxRatio: Double

  @State private var isDragging = false

  var body: some View {
    Rectangle()
      .fill(isDragging ? Ink.secondary : Ink.separator)
      .frame(width: 1)
      .contentShape(Rectangle().inset(by: -4))  // Larger hit area
      .onHover { hovering in
        if hovering {
          NSCursor.resizeLeftRight.push()
        } else {
          NSCursor.pop()
        }
      }
      .gesture(
        DragGesture()
          .onChanged { value in
            isDragging = true
            let newRatio = Double(value.location.x / totalWidth)
            panelRatio = min(maxRatio, max(minRatio, newRatio))
          }
          .onEnded { _ in
            isDragging = false
          }
      )
  }
}

#if canImport(PreviewsMacros)
  #Preview {
    ConversationsPage(appState: AppState(), selectedConversation: .constant(nil))
      .frame(width: 600, height: 800)
      .background(Ink.rowFill)
  }
#endif
