'use client';

import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useSearchParams } from '@tschk/moonshine-next/navigation';
import { motion, AnimatePresence } from 'framer-motion';
import { CalendarDays, CheckSquare, Search as SearchIcon, X } from 'lucide-react';
import { cn } from '@/lib/utils';
import {
  reprocessChanges,
  tileChanges,
  type ConversationChanges,
} from '@/lib/conversationChanges';
import { conversationsForSurface, isFailedConversation } from '@/lib/conversationHome';
import { useConversations } from '@/hooks/useConversations';
import { useActivityFailures } from '@/hooks/useActivityFailures';
import { useAttentionItems } from '@/hooks/useAttentionItems';
import { AttentionItemsSection } from './AttentionItemsSection';
import { useConversation } from '@/hooks/useConversation';
import { useRecaps } from '@/hooks/useRecaps';
import { useSearchConversations } from '@/hooks/useSearchConversations';
import { useLocalStorage } from '@/hooks/useLocalStorage';
import { useChat } from '@/components/chat/ChatContext';
import { useAuth } from '@/components/auth/AuthProvider';
import { ConversationDetailPanel } from '@/components/conversations/ConversationDetailPanel';
import { DateFilter, type DateRange } from '@/components/conversations/DateFilter';
import { MergeActionBar } from '@/components/conversations/MergeActionBar';
import { MergeConfirmationDialog } from '@/components/conversations/MergeConfirmationDialog';
import { DeleteConversationsDialog } from '@/components/conversations/DeleteConversationsDialog';
import {
  FolderTabs,
  FolderTabsSkeleton,
  FOLDER_ALL,
  FOLDER_STARRED,
  FOLDER_ACTIVITY,
} from '@/components/conversations/FolderTabs';
import {
  FolderDialog,
  DeleteFolderDialog,
} from '@/components/conversations/FolderDialog';
import { LoadError } from '@/components/ui/LoadError';
import { MoveFolderDialog } from '@/components/conversations/MoveFolderDialog';
import { RecapDetailPanel } from '@/components/recaps/RecapDetailPanel';
import { GenerateRecapAction } from '@/components/recaps/GenerateRecapAction';
import { Button } from '@/components/ui/button';
import { ConversationGallery, ConversationGallerySkeleton } from './ConversationGallery';
import { ResizeHandle } from '@/components/ui/ResizeHandle';
import { PageToolbar } from '@/components/layout/PageToolbar';
import { useSessionToast } from '@/components/ui/useSessionToast';
import { cacheSession } from '@/lib/cache';
import { TextSwap } from '@/components/ui/TextSwap';
import {
  getHomeFailurePlacement,
  mergeConversations,
  getFolders,
  createFolder,
  updateFolder,
  deleteFolder,
  bulkMoveConversationsToFolder,
  toggleStarred,
  deleteConversation,
} from '@/lib/api';
import type { Conversation } from '@/types/conversation';
import type { DailySummary } from '@/types/recap';
import type { Folder, CreateFolderRequest, UpdateFolderRequest } from '@/types/folder';
import { buildTimelineDayGroups, countTimelineItems } from '@/lib/conversationTimeline';
import { useLiveRecordingPreview } from '@/hooks/useLiveRecordingPreview';
import { selectConversationSummary } from '@/lib/conversationSummarySelection';
import {
  MIN_CONVERSATION_GALLERY_WIDTH,
  resizeConversationDetailPanel,
} from '@/lib/conversationPanelSizing';

// Detail pane width constraints
const DEFAULT_PANEL_WIDTH = 480;

type Selection =
  | { kind: 'conversation'; id: string; userOpen?: boolean }
  | { kind: 'recap'; id: string }
  | null;

export function ConversationSplitView() {
  const { user } = useAuth();
  const { setContext } = useChat();
  const { showToast } = useSessionToast();
  const [isCurrentSession] = useState(cacheSession);
  const searchParams = useSearchParams();
  const urlConversationId = searchParams.get('id');
  const urlRecapId = searchParams.get('recap');

  const [selection, setSelectionState] = useState<Selection>(
    urlRecapId
      ? { kind: 'recap', id: urlRecapId }
      : urlConversationId
      ? { kind: 'conversation', id: urlConversationId }
      : null,
  );
  const selectionRef = useRef(selection);
  const setSelection = useCallback((nextSelection: Selection) => {
    selectionRef.current = nextSelection;
    setSelectionState(nextSelection);
  }, []);
  const [selectedRecap, setSelectedRecap] = useState<DailySummary | null>(null);

  const selectedConversationId = selection?.kind === 'conversation' ? selection.id : null;

  // Track if we should prevent auto-select (e.g., when user explicitly navigates to list view)
  const preventAutoSelect = useRef(false);

  // Search state
  const [searchQuery, setSearchQuery] = useState('');
  const [submittedSearchQuery, setSubmittedQueryState] = useState('');
  // A card retry can finish after the search was changed or cleared.
  const submittedQueryRef = useRef('');
  const setSubmittedSearchQuery = useCallback((query: string) => {
    submittedQueryRef.current = query;
    setSubmittedQueryState(query);
  }, []);
  const {
    results: searchResults,
    loading: searchLoading,
    error: searchError,
    currentPage,
    totalPages,
    loadMore: loadMoreSearch,
    search: performSearch,
    clear: clearSearch,
    updateConversation: updateSearchResult,
    removeConversations: removeSearchResults,
  } = useSearchConversations();

  // Date filter state
  const [filterDate, setFilterDate] = useState<DateRange | null>(null);

  // Resizable detail pane width
  const [panelWidth, setPanelWidth] = useLocalStorage(
    'omi-timeline-detail-width',
    DEFAULT_PANEL_WIDTH,
  );
  const splitViewRef = useRef<HTMLDivElement>(null);
  const [detailResizing, setDetailResizing] = useState(false);

  // Selection mode state (for merge feature)
  const [isSelectionMode, setIsSelectionMode] = useState(false);
  const [checkedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [mergingIds, setMergingIds] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<{
    scope: string;
    rows: Conversation[];
    checkedIds: Set<string>;
  } | null>(null);
  const [mergeLoading, setMergeLoading] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [deleteLoading, setDeleteLoading] = useState(false);

  // Folder state
  const [folders, setFolders] = useState<Folder[]>([]);
  const [foldersLoading, setFoldersLoading] = useState(true);
  const [foldersError, setFoldersError] = useState(false);
  const [selectedFolderId, setSelectedFolderId] = useState<string>(FOLDER_ALL);
  const [folderSwitching, setFolderSwitching] = useState(false);
  const [showFolderDialog, setShowFolderDialog] = useState(false);
  const [editingFolder, setEditingFolder] = useState<Folder | null>(null);
  const [deletingFolder, setDeletingFolder] = useState<Folder | null>(null);
  const [showMoveDialog, setShowMoveDialog] = useState(false);
  const [folderActionLoading, setFolderActionLoading] = useState(false);
  const [movingToFolderId, setMovingToFolderId] = useState<string | null>(null);

  // Calculate filter params for conversations (date and folder)
  const conversationFilterParams = useMemo(() => {
    const params: {
      startDate?: Date;
      endDate?: Date;
      folderId?: string;
      starred?: boolean;
    } = {};

    if (filterDate) {
      const startDate = new Date(filterDate.start);
      startDate.setHours(0, 0, 0, 0);
      const endDate = new Date(filterDate.end);
      endDate.setHours(23, 59, 59, 999);
      params.startDate = startDate;
      params.endDate = endDate;
    }

    // Add folder filter (only for user folders, not 'all' or 'starred')
    if (
      selectedFolderId &&
      selectedFolderId !== FOLDER_ALL &&
      selectedFolderId !== FOLDER_STARRED &&
      selectedFolderId !== FOLDER_ACTIVITY
    ) {
      params.folderId = selectedFolderId;
    }

    // Starred conversations come from the server: older ones are not on the
    // pages already loaded for All.
    if (selectedFolderId === FOLDER_STARRED) {
      params.starred = true;
    }

    return params;
  }, [filterDate, selectedFolderId]);

  const {
    conversations,
    loading: listLoading,
    error: listError,
    hasMore,
    loadMore,
    refresh,
    updateConversation,
    removeConversations,
  } = useConversations(conversationFilterParams);

  const {
    recaps,
    loading: recapsLoading,
    error: recapsError,
    refresh: refreshRecaps,
    hasMore: recapsHasMore,
    loadMore: loadMoreRecaps,
    getRecapDetail,
    generateForDate,
  } = useRecaps({ accountId: user?.uid });

  const {
    conversation: selectedConversation,
    loading: detailLoading,
    error: detailError,
    refresh: retryDetail,
    update: updateSelectedConversation,
  } = useConversation(selectedConversationId, {
    userOpen: selection?.kind === 'conversation' && selection.userOpen,
  });

  // Update chat context when the selected tile changes. Recaps and
  // conversations both feed "ask about this", so both write the same context.
  useEffect(() => {
    if (selection?.kind === 'conversation' && selectedConversation) {
      setContext({
        type: 'conversation',
        id: selectedConversation.id,
        title: selectedConversation.structured.title,
        summary: selectConversationSummary(selectedConversation).content,
      });
    } else if (selection?.kind === 'recap' && selectedRecap) {
      setContext({
        type: 'recap',
        id: selectedRecap.id,
        title: selectedRecap.headline || `Daily Recap - ${selectedRecap.date}`,
        summary: selectedRecap.overview,
      });
    } else {
      setContext(null);
    }
  }, [selection, selectedConversation, selectedRecap, setContext]);

  // Clear chat context when the timeline unmounts
  useEffect(() => {
    return () => setContext(null);
  }, [setContext]);

  // Track the previous URL conversation ID to detect when it changes
  const prevUrlConversationIdRef = useRef(urlConversationId);
  const prevUrlRecapIdRef = useRef(urlRecapId);

  // Update selection when URL changes (e.g., navigating from a notification or bottom nav)
  useEffect(() => {
    const prevUrlId = prevUrlConversationIdRef.current;
    prevUrlConversationIdRef.current = urlConversationId;

    // URL has a conversation ID - select it
    if (urlConversationId) {
      setSelection({ kind: 'conversation', id: urlConversationId });
      preventAutoSelect.current = false; // Allow auto-select on future loads
    }
    // URL changed from having an ID to not having one (user clicked Timeline in nav)
    else if (prevUrlId !== null && urlConversationId === null) {
      setSelection(null);
      preventAutoSelect.current = true; // Prevent auto-select to stay on gallery view
    }
  }, [urlConversationId]);

  // A recap deep link opens its recap once, not again each time the list changes.
  useEffect(() => {
    const prevUrlRecapId = prevUrlRecapIdRef.current;
    prevUrlRecapIdRef.current = urlRecapId;

    if (!urlRecapId) {
      if (prevUrlRecapId !== null) {
        setSelectedRecap(null);
        if (!urlConversationId) {
          setSelection(null);
          preventAutoSelect.current = true;
        }
      }
      return;
    }

    setSelection({ kind: 'recap', id: urlRecapId });
    preventAutoSelect.current = false;
    setSelectedRecap(recaps.find((r) => r.id === urlRecapId) ?? null);
    void getRecapDetail(urlRecapId).then((fullRecap) => {
      const activeSelection = selectionRef.current;
      if (
        fullRecap &&
        activeSelection?.kind === 'recap' &&
        activeSelection.id === fullRecap.id
      ) {
        setSelectedRecap(fullRecap);
      }
    });
  }, [urlConversationId, urlRecapId, getRecapDetail]);

  // Until its full recap arrives, a deep link shows what the list knows of it.
  useEffect(() => {
    if (selection?.kind !== 'recap' || selectedRecap) return;
    const known = recaps.find((r) => r.id === selection.id);
    if (known) setSelectedRecap(known);
  }, [selection, selectedRecap, recaps]);

  // Determine if we're showing search results or regular list
  const isSearching = submittedSearchQuery.length > 0;
  const moreResults = currentPage < totalPages;

  const [failurePlacement, setFailurePlacement] = useState(false);
  useEffect(() => {
    let current = true;
    let sequence = 0;
    setFailurePlacement(false);
    async function reload() {
      const request = ++sequence;
      let confirmed = false;
      try {
        confirmed = await getHomeFailurePlacement();
      } catch {
        /* Restore previous placement. */
      }
      if (!current || request !== sequence) return;
      setFailurePlacement(confirmed);
      if (!confirmed)
        setSelectedFolderId((previous) =>
          previous === FOLDER_ACTIVITY ? FOLDER_ALL : previous,
        );
    }
    void reload();
    window.addEventListener('focus', reload);
    return () => {
      current = false;
      window.removeEventListener('focus', reload);
    };
  }, [user?.uid]);

  const {
    failures: knownFailures,
    forget: forgetFailures,
    resolveRetry,
  } = useActivityFailures(conversations, searchResults, user?.uid);

  const attention = useAttentionItems(failurePlacement, user?.uid, resolveRetry);

  // The Starred list is fetched starred-only, but search results (and the previous
  // tab's page while that fetch is in flight) are not, so keep filtering here.
  const visibleConversations = useMemo(() => {
    const loaded =
      selectedFolderId === FOLDER_ACTIVITY
        ? knownFailures.filter(
            (row) =>
              !attention.conversationIds.has(row.id) &&
              (!isSearching || searchResults.some((match) => match.id === row.id)),
          )
        : isSearching
        ? searchResults
        : conversations;
    const source = conversationsForSurface(
      loaded.filter((row) => row.status !== 'in_progress'),
      selectedFolderId === FOLDER_ACTIVITY,
      failurePlacement,
    );
    if (selectedFolderId === FOLDER_STARRED) {
      return source.filter((c) => c.starred);
    }
    return source;
  }, [
    isSearching,
    searchResults,
    conversations,
    selectedFolderId,
    failurePlacement,
    knownFailures,
    attention.conversationIds,
  ]);

  // Recaps only belong in the unfiltered gallery: a search, a date filter or a
  // folder is a question about conversations, and a day summary cannot answer it.
  const visibleRecaps = useMemo(() => {
    if (isSearching || filterDate || selectedFolderId !== FOLDER_ALL) return [];
    return recaps;
  }, [isSearching, filterDate, selectedFolderId, recaps]);

  const live = useLiveRecordingPreview(
    user?.uid,
    !searchQuery &&
      !isSearching &&
      !filterDate &&
      selectedFolderId === FOLDER_ALL &&
      !isSelectionMode,
    refresh,
    conversations,
  );
  const dayGroups = useMemo(
    () =>
      buildTimelineDayGroups({
        conversations: live.row
          ? [live.row, ...visibleConversations]
          : visibleConversations,
        recaps: visibleRecaps,
        pinnedId: live.pinnedId,
      }),
    [visibleConversations, visibleRecaps, live.row, live.pinnedId],
  );

  const isLoading = isSearching ? searchLoading : listLoading || folderSwitching;
  const isEmpty = !isLoading && countTimelineItems(dayGroups) === 0;

  // Auto-select the newest tile on load (only if no URL param and not explicitly showing the gallery)
  useEffect(() => {
    if (selection || urlConversationId || urlRecapId) return;
    const waitingForRecaps =
      !isSearching && !filterDate && selectedFolderId === FOLDER_ALL && recapsLoading;
    if (listLoading || waitingForRecaps || preventAutoSelect.current) return;

    const firstItem = dayGroups
      .flatMap((group) => group.items)
      .find(
        (item) =>
          item.kind !== 'conversation' || item.conversation.status !== 'in_progress',
      );
    // Completing the only preview must not open the detail over the gallery.
    if (
      !firstItem ||
      (firstItem.kind === 'conversation' && firstItem.id === live.pinnedId)
    )
      return;

    if (firstItem.kind === 'recap') {
      setSelection({ kind: 'recap', id: firstItem.id });
      setSelectedRecap(firstItem.recap);
    } else {
      setSelection({ kind: 'conversation', id: firstItem.id });
    }
  }, [
    dayGroups,
    live.pinnedId,
    filterDate,
    isSearching,
    listLoading,
    recapsLoading,
    selectedFolderId,
    selection,
    urlConversationId,
    urlRecapId,
  ]);

  // Clear folder switching state when loading completes
  useEffect(() => {
    if (!listLoading && folderSwitching) {
      setFolderSwitching(false);
    }
  }, [listLoading, folderSwitching]);

  function exitDetail() {
    setSelection(null);
    preventAutoSelect.current = true;
  }

  const handleConversationClick = useCallback((conversation: Conversation) => {
    setSelection({ kind: 'conversation', id: conversation.id, userOpen: true });
    setSelectedRecap(null);
    preventAutoSelect.current = false; // Re-enable auto-select for future visits
  }, []);

  const handleRecapClick = useCallback(
    async (recap: DailySummary) => {
      setSelection({ kind: 'recap', id: recap.id });
      setSelectedRecap(recap);
      preventAutoSelect.current = false;

      // The list endpoint returns a trimmed recap; the detail pane needs the rest.
      const fullRecap = await getRecapDetail(recap.id);
      if (fullRecap) {
        setSelectedRecap((current) =>
          current?.id === fullRecap.id ? fullRecap : current,
        );
      }
    },
    [getRecapDetail],
  );

  // Conversations page first, then recaps, so one scroller drives both sources.
  const handleLoadMore = useCallback(() => {
    if (isSearching) return void loadMoreSearch();
    if (hasMore) void loadMore();
    if (recapsHasMore) void loadMoreRecaps();
  }, [isSearching, loadMoreSearch, hasMore, loadMore, recapsHasMore, loadMoreRecaps]);

  // A recorded change shows in the open conversation and on its tile alike.
  const applyChanges = useCallback(
    (id: string, changes: ConversationChanges) => {
      updateSelectedConversation(id, changes);
      const shown = tileChanges(changes);
      if (!Object.keys(shown).length) return;
      updateConversation(id, shown);
      updateSearchResult(id, shown);
    },
    [updateSelectedConversation, updateConversation, updateSearchResult],
  );

  const handleDetailUpdate = useCallback(
    (updated: Conversation, changes = reprocessChanges(updated)) =>
      applyChanges(updated.id, changes),
    [applyChanges],
  );

  // Reprocess returns the authoritative new attempt/result. Show it, then reload the
  // feed.
  const handleRetryUpdate = useCallback(
    (updated: Conversation) => {
      if (!isFailedConversation(updated)) resolveRetry(updated.id);
      applyChanges(updated.id, reprocessChanges(updated));
      void refresh();
      if (submittedQueryRef.current) void performSearch(submittedQueryRef.current);
    },
    [applyChanges, refresh, performSearch, resolveRetry],
  );

  // Handle star toggle
  const handleStarToggle = useCallback(
    async (id: string, starred: boolean) => {
      try {
        await toggleStarred(id, starred);
      } catch (error) {
        console.error('Failed to toggle starred:', error);
        showToast('Failed to update starred status. Please try again.', 'error');
        // The tile already shows the change; rethrow so it takes it back
        throw error;
      }
      // Saving it already reloads the list; the open conversation and results do not.
      applyChanges(id, { starred });
    },
    [applyChanges, showToast],
  );

  // Handle folder selection with loading state
  const handleFolderSelect = useCallback(
    (folderId: string) => {
      if (folderId !== selectedFolderId) {
        // Every tab, Starred included, loads its own list from the server
        setFolderSwitching(true);
        setSelectedFolderId(folderId);
      }
    },
    [selectedFolderId],
  );

  // Handle search
  const handleSearchQueryChange = useCallback(
    (query: string) => {
      setSearchQuery(query);
      if (!query.trim() && submittedSearchQuery) {
        setSubmittedSearchQuery('');
        clearSearch();
      }
    },
    [submittedSearchQuery, setSubmittedSearchQuery, clearSearch],
  );

  const handleSearch = useCallback(
    (query: string) => {
      const submittedQuery = query.trim();
      setSubmittedSearchQuery(submittedQuery);
      if (submittedQuery) {
        performSearch(submittedQuery);
      } else {
        clearSearch();
      }
    },
    [performSearch, setSubmittedSearchQuery, clearSearch],
  );

  // Handle date filter change
  const handleDateFilterChange = useCallback(
    (range: DateRange | null) => {
      setFilterDate(range);
      setSelection(null); // Reset selection to auto-select first from new results
      // Clear search when changing date filter
      if (searchQuery || submittedSearchQuery) {
        setSearchQuery('');
        setSubmittedSearchQuery('');
        clearSearch();
      }
    },
    [searchQuery, submittedSearchQuery, setSubmittedSearchQuery, clearSearch],
  );

  // Handle resize. The detail pane sits on the right, so dragging the handle
  // right shrinks it — the delta is inverted relative to a left-hand list.
  const handleResize = useCallback(
    (delta: number) => {
      setPanelWidth((prev) => {
        return resizeConversationDetailPanel(
          prev,
          delta,
          splitViewRef.current?.clientWidth ?? window.innerWidth,
        );
      });
    },
    [setPanelWidth],
  );

  const handleResetWidth = useCallback(() => {
    setPanelWidth(DEFAULT_PANEL_WIDTH);
  }, [setPanelWidth]);

  // Selection mode handlers
  const enterSelectionMode = useCallback(() => {
    setIsSelectionMode(true);
    setSelectedIds(new Set());
    setSelection(null); // Deselect any viewed tile
    preventAutoSelect.current = true; // Stay on the gallery instead of re-selecting the newest tile
  }, []);

  // Enter selection mode and select the specified card (for double-click)
  const enterSelectionModeWithId = useCallback((id: string) => {
    setIsSelectionMode(true);
    setSelectedIds(new Set([id]));
    setSelection(null); // Deselect any viewed tile
    preventAutoSelect.current = true; // Stay on the gallery instead of re-selecting the newest tile
  }, []);

  const exitSelectionMode = useCallback(() => {
    setIsSelectionMode(false);
    setSelectedIds(new Set());
    setPreview(null);
  }, []);

  const toggleSelection = useCallback((id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);

  // Use the actual gallery rows, including surface and timeline filtering.
  const rows: Conversation[] = [];
  const selected = new Map<string, Conversation>();
  if (isSelectionMode) {
    for (const { items } of dayGroups) {
      for (const item of items) {
        if (item.kind !== 'conversation') continue;
        rows.push(item.conversation);
        if (checkedIds.has(item.id)) selected.set(item.id, item.conversation);
      }
    }
  }
  const selectedIds = new Set(selected.keys());
  const scope = JSON.stringify([
    user?.uid,
    submittedSearchQuery,
    selectedFolderId,
    filterDate,
  ]);
  const showMergeConfirm =
    preview?.scope === scope &&
    preview.checkedIds === checkedIds &&
    preview.rows.length === rows.length &&
    rows.every((row, i) => row === preview.rows[i]);

  useEffect(() => {
    if (!showMergeConfirm) setPreview(null);
  }, [showMergeConfirm]);

  function handleMergeClick() {
    if (selectedIds.size >= 2) setPreview({ scope, rows, checkedIds });
  }

  async function handleMergeConfirm() {
    if (!showMergeConfirm || mergeLoading || selectedIds.size < 2) return;

    setMergeLoading(true);
    try {
      // Mark selected conversations as merging
      setMergingIds(new Set(selectedIds));

      // Call merge API
      await mergeConversations(Array.from(selectedIds), true);

      // Exit selection mode and close dialog
      setPreview(null);
      setIsSelectionMode(false);
      setSelectedIds(new Set());

      // Refresh the list to show the new merged conversation
      await refresh();
    } catch (error) {
      console.error('Failed to merge conversations:', error);
      showToast('Failed to merge conversations. Please try again.', 'error');
    } finally {
      setMergeLoading(false);
      setMergingIds(new Set());
    }
  }

  // Handle delete button click - open confirmation dialog
  const handleDeleteClick = useCallback(() => {
    if (selectedIds.size >= 1) {
      setShowDeleteConfirm(true);
    }
  }, [selectedIds.size]);

  // The server has deleted these: they leave the list, the search and the detail pane.
  const handleDeleted = useCallback(
    async (ids: string[]) => {
      if (!ids.length || !isCurrentSession()) return;
      forgetFailures(ids);
      removeConversations(ids);
      removeSearchResults(ids);
      const open = selectionRef.current;
      if (open?.kind === 'conversation' && ids.includes(open.id)) setSelection(null);
      await refresh();
    },
    [
      forgetFailures,
      isCurrentSession,
      refresh,
      removeConversations,
      removeSearchResults,
      setSelection,
    ],
  );

  // Handle delete confirmation
  const handleDeleteConfirm = useCallback(async () => {
    if (selectedIds.size < 1) return;

    setDeleteLoading(true);
    const ids = Array.from(selectedIds);
    const results = await Promise.allSettled(ids.map((id) => deleteConversation(id)));
    if (!isCurrentSession()) return;
    const failed = ids.filter((_, i) => results[i].status === 'rejected');
    const deleted = ids.filter((_, i) => results[i].status === 'fulfilled');
    // What could not be deleted stays selected, to try again.
    setSelectedIds(new Set(failed));
    if (failed.length) {
      console.error('Failed to delete conversations:', results);
      showToast('Failed to delete conversations. Please try again.', 'error');
    } else {
      setShowDeleteConfirm(false);
      setIsSelectionMode(false);
    }
    await handleDeleted(deleted);
    setDeleteLoading(false);
  }, [selectedIds, isCurrentSession, handleDeleted, showToast]);

  // ============================================================================
  // Folder handlers
  // ============================================================================

  // Read the folders, on mount and after any folder action. A failed read keeps the
  // folders on screen.
  const refreshFolders = useCallback(async () => {
    try {
      const data = await getFolders();
      setFolders(data);
      setFoldersError(false);
    } catch (error) {
      console.error('Failed to load folders:', error);
      setFoldersError(true);
    } finally {
      setFoldersLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshFolders();
  }, [refreshFolders]);

  const handleCreateFolder = useCallback(() => {
    setEditingFolder(null);
    setShowFolderDialog(true);
  }, []);

  const handleEditFolder = useCallback((folder: Folder) => {
    setEditingFolder(folder);
    setShowFolderDialog(true);
  }, []);

  const handleFolderSubmit = useCallback(
    async (data: CreateFolderRequest | UpdateFolderRequest) => {
      setFolderActionLoading(true);
      try {
        if (editingFolder) {
          await updateFolder(editingFolder.id, data);
        } else {
          await createFolder(data as CreateFolderRequest);
        }
        setShowFolderDialog(false);
        setEditingFolder(null);
        await refreshFolders();
      } catch (error) {
        console.error('Failed to save folder:', error);
      } finally {
        setFolderActionLoading(false);
      }
    },
    [editingFolder, refreshFolders],
  );

  const handleDeleteFolderConfirm = useCallback(async () => {
    if (!deletingFolder) return;

    setFolderActionLoading(true);
    try {
      await deleteFolder(deletingFolder.id);
      // If we were viewing this folder, go back to All
      if (selectedFolderId === deletingFolder.id) {
        setSelectedFolderId(FOLDER_ALL);
      }
      setDeletingFolder(null);
      await refreshFolders();
      await refresh(); // Refresh conversations as they may have moved
    } catch (error) {
      console.error('Failed to delete folder:', error);
    } finally {
      setFolderActionLoading(false);
    }
  }, [deletingFolder, selectedFolderId, refreshFolders, refresh]);

  const handleMoveToFolderClick = useCallback(() => {
    if (selectedIds.size >= 1) {
      setShowMoveDialog(true);
    }
  }, [selectedIds.size]);

  const handleMoveToFolder = useCallback(
    async (folderId: string) => {
      if (selectedIds.size < 1) return;

      setMovingToFolderId(folderId);
      try {
        await bulkMoveConversationsToFolder(folderId, Array.from(selectedIds));

        // Exit selection mode and close dialog
        setShowMoveDialog(false);
        setIsSelectionMode(false);
        setSelectedIds(new Set());

        // Refresh both folders and conversations
        await Promise.all([refreshFolders(), refresh()]);
      } catch (error) {
        console.error('Failed to move conversations:', error);
        showToast('Failed to move conversations. Please try again.', 'error');
      } finally {
        setMovingToFolderId(null);
      }
    },
    [selectedIds, refreshFolders, refresh, showToast],
  );

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <PageToolbar
        search={{
          value: searchQuery,
          onChange: handleSearchQueryChange,
          onSubmit: handleSearch,
          placeholder: 'Search conversations...',
        }}
        controls={
          <div className="min-w-0 flex-1">
            {foldersLoading ? (
              <FolderTabsSkeleton />
            ) : (
              <FolderTabs
                folders={folders}
                showActivity={failurePlacement}
                selectedFolderId={selectedFolderId}
                onSelectFolder={handleFolderSelect}
                onCreateFolder={handleCreateFolder}
                onEditFolder={handleEditFolder}
                onDeleteFolder={(folder) => setDeletingFolder(folder)}
                loading={folderActionLoading}
              />
            )}
          </div>
        }
        actions={
          // On phones these get a row below the search field, lined up with its edges.
          <div className="relative flex flex-wrap items-center max-sm:-mx-3 max-sm:grow max-sm:basis-full max-sm:justify-between sm:gap-2 lg:contents">
            <GenerateRecapAction
              key={user?.uid}
              generate={generateForDate}
              onCreated={(recap) => {
                preventAutoSelect.current = true;
                setSelectedRecap(recap);
                setSelection({ kind: 'recap', id: recap.id });
              }}
            />
            <DateFilter
              selectedRange={filterDate}
              onRangeChange={handleDateFilterChange}
              // The calendar opens from the row's edge there, or it would leave the screen.
              className="max-sm:static"
            />

            {/* Select/Cancel button for merge mode */}
            <button
              onClick={isSelectionMode ? exitSelectionMode : enterSelectionMode}
              className={cn(
                'flex flex-shrink-0 items-center gap-1.5 whitespace-nowrap rounded-control px-3 py-1.5',
                'text-sm font-medium transition-colors',
                isSelectionMode
                  ? 'bg-white text-bg-primary hover:bg-white/90'
                  : 'text-text-secondary hover:bg-bg-tertiary hover:text-text-primary',
              )}
            >
              <span className="t-icon-swap" data-state={isSelectionMode ? 'b' : 'a'}>
                <span className="t-icon" data-icon="a">
                  <CheckSquare className="h-4 w-4" />
                </span>
                <span className="t-icon" data-icon="b">
                  <X className="h-4 w-4" />
                </span>
              </span>
              <TextSwap text={isSelectionMode ? 'Cancel' : 'Select'} />
            </button>
          </div>
        }
        below={
          (isSearching ||
            filterDate ||
            selectedFolderId === FOLDER_STARRED ||
            isSelectionMode) && (
            <>
              {/* Active filter indicators */}
              {(isSearching || filterDate || selectedFolderId === FOLDER_STARRED) && (
                <div className="flex items-center gap-2 text-xs text-text-tertiary">
                  {isSearching && !searchError && !searchLoading && (
                    <span className="flex items-center gap-1 rounded-chip bg-bg-tertiary px-2 py-0.5">
                      <SearchIcon className="h-3 w-3" />
                      {searchResults.length}{' '}
                      {searchResults.length === 1 ? 'result' : 'results'}
                    </span>
                  )}
                  {filterDate && (
                    <span className="rounded-chip bg-bg-tertiary px-2 py-0.5 text-text-secondary">
                      Filtered by date
                    </span>
                  )}
                  {selectedFolderId === FOLDER_STARRED && (
                    <span className="rounded-chip bg-bg-tertiary px-2 py-0.5 text-text-secondary">
                      Showing starred only
                    </span>
                  )}
                </div>
              )}

              {/* Inline Merge Action Bar - shows when in selection mode */}
              {isSelectionMode && (
                <div className="mt-2">
                  <MergeActionBar
                    selectedCount={selectedIds.size}
                    onCancel={exitSelectionMode}
                    onMerge={handleMergeClick}
                    onMoveToFolder={handleMoveToFolderClick}
                    onDelete={handleDeleteClick}
                    isLoading={mergeLoading || deleteLoading}
                    inline
                  />
                </div>
              )}
            </>
          )
        }
      />

      {/* Gallery + detail pane */}
      <div ref={splitViewRef} className="flex w-full flex-1 overflow-hidden">
        {/* Gallery */}
        <div
          className={cn(
            'flex h-full min-w-0 flex-1 flex-col overflow-hidden bg-bg-primary',
            // On mobile, hide the gallery when a tile is open
            selection ? 'hidden lg:flex' : 'flex',
          )}
        >
          {/* Loading state */}
          {isLoading && dayGroups.length === 0 && (
            <div className="flex-1 overflow-y-auto pt-4">
              <ConversationGallerySkeleton />
            </div>
          )}

          {/* Error state */}
          {isSearching && searchError && (
            <LoadError
              className="m-5"
              what="your search"
              note={searchResults.length > 0 ? 'Showing previous results' : undefined}
              retrying={searchLoading}
              onRetry={() => void performSearch(submittedSearchQuery)}
            />
          )}
          {foldersError && (
            <LoadError className="m-5" what="your folders" onRetry={refreshFolders} />
          )}
          {listError && !isSearching && (
            <LoadError
              className="m-5"
              what="your conversations"
              retrying={listLoading}
              onRetry={refresh}
            />
          )}

          {failurePlacement && selectedFolderId === FOLDER_ACTIVITY && (
            <AttentionItemsSection
              {...attention}
              onRetry={attention.retry}
              onOpen={(id) => {
                setSelection({ kind: 'conversation', id, userOpen: true });
                setSelectedRecap(null);
                preventAutoSelect.current = false;
              }}
            />
          )}

          {/* Empty state */}
          {recapsError &&
            !isSearching &&
            !filterDate &&
            selectedFolderId === FOLDER_ALL && (
              <LoadError
                className="m-5"
                what="your daily recaps"
                retrying={recapsLoading}
                onRetry={() => void refreshRecaps()}
              />
            )}
          {isSearching &&
            !searchError &&
            moreResults &&
            !searchLoading &&
            dayGroups.length === 0 && (
              <Button variant="ghost" onClick={handleLoadMore}>
                Load more results
              </Button>
            )}
          {isEmpty &&
            !(isSearching ? moreResults || searchError : listError || recapsError) &&
            !(
              selectedFolderId === FOLDER_ACTIVITY &&
              (attention.items.length || attention.loadError)
            ) && (
              <div className="flex flex-1 flex-col items-center justify-center py-12 text-center">
                <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-section bg-bg-tertiary">
                  {isSearching ? (
                    <SearchIcon className="h-6 w-6 text-text-quaternary" />
                  ) : (
                    <CalendarDays className="h-6 w-6 text-text-quaternary" />
                  )}
                </div>
                <p className="text-sm text-text-tertiary">
                  {isSearching
                    ? 'No conversations found'
                    : filterDate
                    ? 'Nothing on this date'
                    : selectedFolderId === FOLDER_STARRED
                    ? 'No starred conversations'
                    : selectedFolderId === FOLDER_ACTIVITY
                    ? 'No failed conversations'
                    : selectedFolderId !== FOLDER_ALL
                    ? 'No conversations in this folder'
                    : 'Your timeline is empty'}
                </p>
              </div>
            )}

          {dayGroups.length > 0 && (
            <div className="flex-1 overflow-hidden pt-4">
              <ConversationGallery
                showFailedStatus={
                  failurePlacement && selectedFolderId === FOLDER_ACTIVITY
                }
                groups={dayGroups}
                selectedId={selection?.id ?? null}
                onConversationClick={handleConversationClick}
                onRecapClick={handleRecapClick}
                onStarToggle={handleStarToggle}
                onConversationUpdate={handleRetryUpdate}
                onRetryResolved={failurePlacement ? resolveRetry : undefined}
                isSelectionMode={isSelectionMode}
                selectedIds={selectedIds}
                onSelect={toggleSelection}
                mergingIds={mergingIds}
                onEnterSelectionMode={enterSelectionModeWithId}
                hasMore={
                  isSearching ? moreResults && !searchError : hasMore || recapsHasMore
                }
                onLoadMore={handleLoadMore}
                loading={isSearching ? searchLoading : listLoading || recapsLoading}
              />
            </div>
          )}
        </div>

        {/* Resize Handle */}
        {selection && (
          <ResizeHandle
            onResize={handleResize}
            onResizeStart={() => setDetailResizing(true)}
            onResizeEnd={() => setDetailResizing(false)}
            onDoubleClick={handleResetWidth}
            className="hidden lg:flex"
          />
        )}

        {/* Detail pane. The width is a custom property rather than an inline
            `width` so the responsive layout can override it: below `lg` the
            gallery is not beside the pane, so the pane is the whole screen. */}
        {selection && (
          <div
            style={
              {
                '--conversation-detail-width': `min(${panelWidth}px, calc(100% - ${MIN_CONVERSATION_GALLERY_WIDTH}px))`,
              } as React.CSSProperties
            }
            data-dragging={detailResizing ? 'true' : undefined}
            className="t-resize flex h-full w-full flex-shrink-0 flex-col overflow-hidden border-l border-stroke bg-bg-pane lg:w-[var(--conversation-detail-width)]"
          >
            <AnimatePresence mode="wait">
              <motion.div
                key={`${selection.kind}-${selection.id}`}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.15 }}
                className="flex-1 overflow-hidden"
              >
                {selection.kind === 'conversation' && detailError ? (
                  <div role="alert" className="m-5 space-x-3 text-sm text-text-secondary">
                    Couldn’t load conversation.
                    <Button variant="ghost" onClick={() => void retryDetail()}>
                      Retry
                    </Button>
                    <Button variant="ghost" onClick={exitDetail}>
                      Back
                    </Button>
                  </div>
                ) : selection.kind === 'conversation' ? (
                  <ConversationDetailPanel
                    conversationId={selection.id}
                    conversation={selectedConversation}
                    loading={detailLoading}
                    userName={user?.displayName || undefined}
                    onBack={exitDetail}
                    onConversationUpdate={handleDetailUpdate}
                    onDelete={() => void handleDeleted([selection.id])}
                  />
                ) : (
                  <RecapDetailPanel
                    recapId={selection.id}
                    recap={selectedRecap}
                    onBack={() => {
                      setSelection(null);
                      preventAutoSelect.current = true;
                    }}
                  />
                )}
              </motion.div>
            </AnimatePresence>
          </div>
        )}
      </div>

      {/* Unmount stale confirm handlers immediately, even during an exit animation. */}
      <MergeConfirmationDialog
        key={String(showMergeConfirm)}
        isOpen={showMergeConfirm}
        conversations={Array.from(selected.values())}
        onConfirm={handleMergeConfirm}
        onCancel={() => setPreview(null)}
        isLoading={mergeLoading}
      />

      {/* Delete Conversations Confirmation Dialog */}
      <DeleteConversationsDialog
        isOpen={showDeleteConfirm}
        count={selectedIds.size}
        onClose={() => setShowDeleteConfirm(false)}
        onConfirm={handleDeleteConfirm}
        isLoading={deleteLoading}
      />

      {/* Create/Edit Folder Dialog */}
      <FolderDialog
        isOpen={showFolderDialog}
        folder={editingFolder}
        onClose={() => {
          setShowFolderDialog(false);
          setEditingFolder(null);
        }}
        onSubmit={handleFolderSubmit}
        isLoading={folderActionLoading}
      />

      {/* Delete Folder Confirmation Dialog */}
      <DeleteFolderDialog
        isOpen={!!deletingFolder}
        folder={deletingFolder}
        onClose={() => setDeletingFolder(null)}
        onConfirm={handleDeleteFolderConfirm}
        isLoading={folderActionLoading}
      />

      {/* Move to Folder Dialog */}
      <MoveFolderDialog
        isOpen={showMoveDialog}
        folders={folders}
        loadError={foldersError}
        onRetry={refreshFolders}
        selectedCount={selectedIds.size}
        onClose={() => setShowMoveDialog(false)}
        onSelectFolder={handleMoveToFolder}
        onCreateFolder={() => {
          setShowMoveDialog(false);
          handleCreateFolder();
        }}
        isLoading={!!movingToFolderId}
        loadingFolderId={movingToFolderId}
      />
    </div>
  );
}
