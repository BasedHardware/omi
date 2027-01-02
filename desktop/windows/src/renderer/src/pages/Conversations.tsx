import type { MergeJobStatusResponse } from '../lib/omiApi.generated'
import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import {
  GanttChartSquare,
  Mic,
  Search,
  CheckSquare,
  MessageSquare,
  Radio,
  Loader2,
  type LucideIcon
} from 'lucide-react'
import type { AxiosRequestConfig } from 'axios'
import { omiApi } from '../lib/apiClient'
import {
  type ConversationMerge,
  conversationsCache,
  subscribeConversations,
  subscribeCloudRefresh,
  subscribeConversationRowChange,
  invalidateConversationsCache,
  notifyConversationRowChange,
  refreshCloudConversations,
  getPendingConversations,
  reconcilePending,
  publishConversationsCache,
  clearCompletedUploads,
  hydrateConversationsFromDisk,
  type ConversationRow
} from '../lib/pageCache'
import { getCacheUid } from '../lib/persistentCache'
import { hideSyncedLocals, reconcileSyncedLocals } from '../lib/sync/conversationsReconcile'
import {
  resyncConversation,
  retryUnsyncedConversations,
  syncBadgeFor
} from '../lib/sync/conversationSync'
import { backfillCandidates, runBackfill, type BackfillProgress } from '../lib/sync/backfill'
import {
  applyFilters,
  groupConversationsByDate,
  hasActiveFilters,
  mergeableRows,
  type ConversationFilters,
  type FilterKind,
  type FolderFilter,
  type DateRange,
  NO_DATE_RANGE
} from '../lib/conversations/filtering'
import {
  appendPage,
  fetchFirstPage,
  fetchOlderPage,
  replaceFirstPage,
  type FetchPage,
  type NextPage
} from '../lib/conversations/cloudPages'
import { SEARCH_DEBOUNCE_MS, buildSearchRequest, searchRows } from '../lib/conversations/search'
import { fetchFolders, loadCachedFolders } from '../lib/conversations/folders'
import { isConversationsPanelActive } from '../lib/conversations/conversationsPanelActivity'
import { removeRows, shouldCommit } from '../lib/conversations/optimistic'
import {
  mergeConversations,
  moveConversationToFolder,
  setConversationStarred,
  setConversationTitle,
  deleteCloudConversation
} from '../lib/conversations/mutations'
import { unfinishedRecordingTitle } from '../lib/conversations/detailFormat'
import { FolderTabsStrip } from '../components/conversations/FolderTabsStrip'
import { DateFilterButton } from '../components/conversations/DateFilterButton'
import { ConversationListRow } from '../components/conversations/ConversationListRow'
import { SelectionActionBar } from '../components/conversations/SelectionActionBar'
import { FolderDialog } from '../components/conversations/FolderDialog'
import { MergeConfirmDialog } from '../components/conversations/MergeConfirmDialog'
import { PageHeader } from '../components/layout/PageHeader'
import { EmptyState } from '../components/ui/EmptyState'
import type { LocalConversation, ConversationFolder } from '../../../shared/types'
import type {
  Conversation as CloudConversation,
  ConversationSearchItem,
  SearchConversationsResponse
} from '../lib/omiApi.generated'

// The "default view" = all folders + no date range. Only this view is written to
// the shared conversationsCache (filtered fetches keep it clean) and it's the only
// one whose warm cache lets the first mount skip a fetch. Type + search don't
// affect this.
function isDefaultView(folder: FolderFilter, dateRange: DateRange): boolean {
  return folder.kind === 'all' && dateRange.start == null && dateRange.end == null
}

// Chat/recording type filter — a client-side segmented control over the merged rows.
const TYPE_TABS: { value: FilterKind; label: string; icon?: LucideIcon }[] = [
  { value: 'all', label: 'All' },
  { value: 'chat', label: 'Chats', icon: MessageSquare },
  { value: 'recording', label: 'Recordings', icon: Radio }
]

function summarize(segments: { text: string }[] | undefined): string {
  if (!segments || segments.length === 0) return ''
  return segments
    .map((s) => s.text)
    .filter(Boolean)
    .join(' ')
}

// apiClient gives up after 5 retries, which takes half a minute. Starting its count at 5
// tells a person who waits for an older page or a search at once, and they can try again.
const NO_RETRY: AxiosRequestConfig & { __retryCount: number } = { __retryCount: 5 }

const fetchListPage: FetchPage = (params) =>
  omiApi.get<CloudConversation[]>('/v1/conversations', { params })
const fetchListPageOnce: FetchPage = (params) =>
  omiApi.get<CloudConversation[]>('/v1/conversations', { params, ...NO_RETRY })

// Older pages read longer ago than this are read again when the page is opened.
const OLDER_PAGES_MAX_AGE_MS = 10 * 60_000

function cloudToRow(c: CloudConversation | ConversationSearchItem): ConversationRow {
  const created = c.created_at ? new Date(c.created_at).getTime() : 0
  return {
    id: c.id,
    title: unfinishedRecordingTitle(c) || c.structured?.title || 'Untitled conversation',
    emoji: c.structured?.emoji || undefined,
    subtitle: c.created_at ? new Date(c.created_at).toLocaleString() : '',
    preview:
      c.structured?.overview || summarize(c.transcript_segments).slice(0, 200) || '(no transcript)',
    source: 'cloud',
    starred: c.starred ?? undefined,
    folderId: c.folder_id ?? null,
    sortAt: created
  }
}

// Legacy admissions have no status endpoint. A filtered or partial page cannot
// establish that the sources disappeared. Probe without publishing these rows.
const LEGACY_POLL_LIMIT = 6
async function legacySourcesGone(job: ConversationMerge, current: () => boolean): Promise<boolean> {
  const all: FolderFilter = { kind: 'all' }
  const seen = new Set<string>()
  let page = await fetchFirstPage<CloudConversation>(fetchListPageOnce, all, NO_DATE_RANGE)
  while (current()) {
    if (page.rows.some((row) => job.ids.includes(row.id))) return false
    if (!page.next || page.rows.some((row) => cloudToRow(row).sortAt < job.through)) return true
    for (const row of page.rows) seen.add(row.id)
    page = await fetchOlderPage<CloudConversation>(
      fetchListPageOnce,
      all,
      NO_DATE_RANGE,
      page.next,
      (id) => seen.has(id)
    )
  }
  return false
}

const isLoadedCloudRow = (r: ConversationRow): boolean => r.source === 'cloud' && !r.pending

/** Pending + cloud + local rows, newest first. A synced local row is hidden while its
 *  cloud twin is loaded, or was removed from the list by the person. */
function mergeRows(
  cloud: ConversationRow[],
  locals: LocalConversation[],
  suppressed: Set<string>
): ConversationRow[] {
  const cloudIds = new Set([...cloud.map((r) => r.id), ...suppressed])
  return [
    ...getPendingConversations(),
    ...cloud,
    ...hideSyncedLocals(locals, cloudIds).map(localToRow)
  ].sort((a, b) => b.sortAt - a.sortAt)
}

type SearchState = {
  query: string
  hits: ConversationRow[]
  /** The next result page, or null after the last one. */
  nextPage: number | null
  status: 'loading' | 'idle' | 'error'
}

function localToRow(c: LocalConversation): ConversationRow {
  const isChat = c.kind === 'chat'
  const rawPreview = isChat
    ? (c.messages?.find((m) => m.role === 'user')?.content ?? '')
    : c.transcript
  const preview = rawPreview
    ? rawPreview.slice(0, 200) + (rawPreview.length > 200 ? '…' : '')
    : isChat
      ? '(empty chat)'
      : '(empty transcript)'
  return {
    id: c.id,
    title: c.title || (isChat ? 'Chat with Omi' : 'Local recording'),
    subtitle: isChat
      ? `${new Date(c.startedAt).toLocaleString()} · ${c.messages?.length ?? 0} messages`
      : `${new Date(c.startedAt).toLocaleString()} · ${Math.round(
          (c.endedAt - c.startedAt) / 1000
        )}s`,
    preview,
    source: 'local',
    localKind: isChat ? 'chat' : 'recording',
    sync: c.syncState === 'done' ? 'done' : syncBadgeFor(c),
    sortAt: c.createdAt
  }
}

function ConversationSkeleton(): React.JSX.Element {
  return (
    <li className="surface-card flex items-center gap-3 p-3">
      <div className="skeleton h-9 w-9 rounded-xl" />
      <div className="min-w-0 flex-1">
        <div className="skeleton mb-1.5 h-4 w-2/5" />
        <div className="skeleton h-3 w-1/4" />
      </div>
    </li>
  )
}

export function Conversations(): React.JSX.Element {
  const { pathname } = useLocation()
  const panelIsActive = isConversationsPanelActive(pathname)
  const navigate = useNavigate()
  // Seed the shared cache from the per-uid cold-start snapshot before the initial
  // state is read, so the list paints last-known rows immediately on app restart
  // instead of a spinner. The revalidating fetch still runs (silently) below.
  hydrateConversationsFromDisk()
  const [rows, setRows] = useState<ConversationRow[]>(conversationsCache.rows ?? [])
  // Show the loading state only when there is genuinely nothing to paint. When a
  // snapshot (or an in-session warm cache) already has rows, skip the spinner.
  const [loading, setLoading] = useState(
    !conversationsCache.loaded && (conversationsCache.rows?.length ?? 0) === 0
  )
  const [error, setError] = useState<Error | null>(() =>
    conversationsCache.error ? new Error(conversationsCache.error) : null
  )
  const [query, setQuery] = useState('')
  const [type, setType] = useState<FilterKind>('all')
  const [folderFilter, setFolderFilter] = useState<FolderFilter>({ kind: 'all' })
  const [dateRange, setDateRange] = useState<DateRange>(NO_DATE_RANGE)
  const [folders, setFolders] = useState<ConversationFolder[]>([])
  const [selectMode, setSelectMode] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [deleting, setDeleting] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<{
    ids: string[]
    timeout: number
  } | null>(null)
  const pendingTimeoutRef = useRef<number | null>(null)
  // Ids hidden from the list and from search results: deleted, in the delete
  // undo-window. The rows themselves stay in state, so a failed delete
  // or Undo only has to drop the id. An id whose delete succeeded stays, so a page or a
  // search that was already in flight can't bring the row back.
  const [suppressed, setSuppressed] = useState<Set<string>>(new Set())
  const suppressedIdsRef = useRef<Set<string>>(suppressed)
  const suppress = useCallback((ids: string[], hidden: boolean): void => {
    const next = new Set(suppressedIdsRef.current)
    for (const id of ids) {
      if (hidden) next.add(id)
      else next.delete(id)
    }
    suppressedIdsRef.current = next
    setSuppressed(next)
  }, [])
  // Older pages: where the next one starts (null = everything is loaded, undefined = the
  // cloud list has not been read yet, e.g. only the cold-start snapshot is showing).
  const [next, setNext] = useState<NextPage | null | undefined>(conversationsCache.next)
  const nextRef = useRef(next)
  const [loadingMore, setLoadingMore] = useState(false)
  const loadingMoreRef = useRef(false)
  const [moreError, setMoreError] = useState(false)
  // The rows on screen, for async code that has to build on them.
  const rowsRef = useRef(rows)
  // The view and time that the loaded pages belong to.
  const loadedViewRef = useRef<{ key: string; at: number } | null>(null)
  const [search, setSearch] = useState<SearchState | null>(null)
  const searchGenRef = useRef(0)
  // Monotonic generation of loadAll() calls — a superseded (stale) fetch must not
  // overwrite fresher rows (fixes the concurrent-refetch clobber).
  const loadGenRef = useRef(0)
  const [merge, setMerge] = useState(conversationsCache.merge)
  // Full local set (including hidden synced rows) — drives the backfill banner.
  const [locals, setLocals] = useState<LocalConversation[]>([])
  const [backfill, setBackfill] = useState<BackfillProgress | null>(null)
  const [backfillRunning, setBackfillRunning] = useState(false)
  const backfillRunningRef = useRef(false)
  // Dialogs.
  const [folderDialog, setFolderDialog] = useState<{ folder?: ConversationFolder } | null>(null)
  const [mergeOpen, setMergeOpen] = useState(false)

  // Folder/starred/date filters are applied SERVER-SIDE (the /v1/conversations
  // query supports them, so cloud pagination stays correct); type stays client-side
  // over the merged rows. Search has its own server route.
  // Only the first page is read here; loadMore() reads the older ones. `through` also
  // reads on until that time, for a change that may be further down the list.
  const viewKey = JSON.stringify([folderFilter, dateRange])

  const commitRows = useCallback(
    (
      merged: ConversationRow[],
      nextPage: NextPage | null | undefined,
      cloud?: CloudConversation[]
    ): void => {
      // Only the default view is the canonical shared cache.
      if (isDefaultView(folderFilter, dateRange)) {
        conversationsCache.next = nextPage
        publishConversationsCache(removeRows(merged, suppressedIdsRef.current), cloud)
      }
      rowsRef.current = merged
      nextRef.current = nextPage
      setRows(merged)
      setNext(nextPage)
    },
    [folderFilter, dateRange]
  )

  const loadAll = useCallback(
    async (showLoading = false): Promise<void> => {
      const recovery = conversationsCache.merge?.settled ? conversationsCache.merge : null
      const boundary = recovery?.through ?? conversationsCache.mergeThrough
      const gen = ++loadGenRef.current
      // The account this fetch belongs to; re-checked before committing so a fetch
      // that resolves after an account switch can't publish A's rows under B.
      const originUid = getCacheUid()
      if (showLoading) setLoading(true)
      clearCompletedUploads()
      conversationsCache.error = null
      setError(null)
      // Older pages can only be kept for the same filters.
      const sameView = loadedViewRef.current?.key === viewKey
      // Preserve the depth already on screen without retaining any stale cloud rows.
      const through =
        boundary !== undefined && sameView
          ? rowsRef.current.reduce(
              (oldest, row) => (isLoadedCloudRow(row) ? Math.min(oldest, row.sortAt) : oldest),
              boundary
            )
          : boundary
      let first: { rows: ConversationRow[]; next: NextPage | null } | null = null
      let cloudLite: CloudConversation[] = []
      try {
        const page = await fetchFirstPage<CloudConversation>(fetchListPage, folderFilter, dateRange)
        cloudLite = page.rows
        let list = page.rows
        let nextPage = page.next
        while (
          through !== undefined &&
          nextPage &&
          !list.some((c) => cloudToRow(c).sortAt < through)
        ) {
          if (!shouldCommit(gen, loadGenRef.current) || getCacheUid() !== originUid) return
          const known = new Set(list.map((c) => c.id))
          const older = await fetchOlderPage<CloudConversation>(
            fetchListPage,
            folderFilter,
            dateRange,
            nextPage,
            (id) => known.has(id)
          )
          list = appendPage(list, older.rows)
          nextPage = older.next
        }
        first = { rows: list.map(cloudToRow), next: nextPage }
      } catch (e) {
        if (!shouldCommit(gen, loadGenRef.current) || getCacheUid() !== originUid) return
        const msg = (e as Error).message
        conversationsCache.error = msg
        setError(new Error(msg))
      }
      if (!shouldCommit(gen, loadGenRef.current) || getCacheUid() !== originUid) return
      let localRows: LocalConversation[] = []
      try {
        // Reconcile: rows still awaiting sync whose cloud twin has now appeared
        // (same started_at/finished_at we posted) are adopted as done — this is
        // what dissolves a "Sync pending" row into its cloud conversation.
        localRows = reconcileSyncedLocals(
          await window.omi.listLocalConversations(),
          cloudLite,
          (id, patch) => window.omi.updateLocalConversationSync(id, patch)
        )
        if (getCacheUid() === originUid) setLocals(localRows)
        // Opportunistic retry of rows still waiting (throttled inside; serial).
        void retryUnsyncedConversations(localRows).then((anyDone) => {
          if (anyDone) refreshCloudConversations()
        })
      } catch (e) {
        console.error('Failed to load local conversations:', e)
      }
      if (!shouldCommit(gen, loadGenRef.current) || getCacheUid() !== originUid) return
      reconcilePending(first?.rows ?? [])
      // Cache-first resilience: a SILENT revalidation whose cloud fetch failed
      // (offline cold start, transient blip) must not wipe the already-shown
      // default-view rows — a hydrated cold-start snapshot or a prior load — down to
      // local-only. Keep the last-known list on screen (the whole point of cache
      // first). An explicit loading fetch (true cold start / filter change) still
      // commits its result, and a new local recording still surfaces via the
      // subscribeConversations live-refresh path.
      const showsThisView =
        sameView || (!loadedViewRef.current && isDefaultView(folderFilter, dateRange))
      if (!first && !showLoading && showsThisView && rowsRef.current.some(isLoadedCloudRow)) {
        setLoading(false)
        return
      }
      const { rows: cloud, next: nextPage } = first
        ? through !== undefined
          ? first
          : replaceFirstPage(
              sameView ? rowsRef.current.filter(isLoadedCloudRow) : [],
              sameView ? nextRef.current : undefined,
              first
            )
        : { rows: [], next: undefined }
      // Synced rows whose cloud twin is loaded are hidden (the cloud row is the real
      // one); if the cloud fetch failed the local copy stays visible.
      commitRows(mergeRows(cloud, localRows, suppressedIdsRef.current), nextPage, cloudLite)
      if (first && recovery && conversationsCache.merge === recovery) {
        conversationsCache.merge = null
        setMerge(null)
      }
      if (first && !sameView) loadedViewRef.current = { key: viewKey, at: Date.now() }
      if (!first) loadedViewRef.current = null
      // An older page still in flight was read against the list this one replaced.
      loadGenRef.current += 1
      setMoreError(false)
      setLoading(false)
    },
    [folderFilter, dateRange, viewKey, commitRows]
  )

  // Keep the job's suppression until a fresh list succeeds. A cached source
  // might have been deleted elsewhere. Each failed read schedules one retry.
  useEffect(() => {
    if (!panelIsActive || !merge?.settled || !error) return
    const timer = window.setTimeout(() => {
      if (conversationsCache.merge === merge && getCacheUid() === merge.uid) void loadAll()
    }, 5000)
    return () => window.clearTimeout(timer)
  }, [panelIsActive, merge, error, loadAll])

  // Read the next older page. Runs when the end of the loaded list comes near the
  // screen, never by itself. A failure keeps every row and offers to try again.
  const loadMore = useCallback(async (): Promise<void> => {
    const at = nextRef.current
    if (!at || loadingMoreRef.current) return
    const gen = loadGenRef.current
    const originUid = getCacheUid()
    const isCurrent = (): boolean =>
      shouldCommit(gen, loadGenRef.current) && getCacheUid() === originUid
    loadingMoreRef.current = true
    setLoadingMore(true)
    setMoreError(false)
    try {
      const known = new Set(rowsRef.current.filter(isLoadedCloudRow).map((r) => r.id))
      const page = await fetchOlderPage<CloudConversation>(
        fetchListPageOnce,
        folderFilter,
        dateRange,
        at,
        (id) => known.has(id)
      )
      const stored = await window.omi.listLocalConversations()
      if (!isCurrent()) return
      const localRows = reconcileSyncedLocals(stored, page.rows, (id, patch) =>
        window.omi.updateLocalConversationSync(id, patch)
      )
      setLocals(localRows)
      const cloud = appendPage(rowsRef.current.filter(isLoadedCloudRow), page.rows.map(cloudToRow))
      commitRows(mergeRows(cloud, localRows, suppressedIdsRef.current), page.next)
    } catch (e) {
      console.warn('Loading older conversations failed:', (e as Error).message)
      if (isCurrent()) setMoreError(true)
    } finally {
      loadingMoreRef.current = false
      setLoadingMore(false)
    }
  }, [folderFilter, dateRange, commitRows])

  // --- Search (server-side; local and already loaded rows are matched on the way) ---

  const runSearch = useCallback(
    async (q: string, page: number): Promise<void> => {
      const gen = ++searchGenRef.current
      const originUid = getCacheUid()
      const isCurrent = (): boolean => gen === searchGenRef.current && getCacheUid() === originUid
      setSearch((s) => ({
        query: q,
        hits: page > 1 && s ? s.hits : [],
        nextPage: page,
        status: 'loading'
      }))
      try {
        const r = await omiApi.post<SearchConversationsResponse>(
          '/v1/conversations/search',
          buildSearchRequest(q, dateRange, page),
          NO_RETRY
        )
        if (!Array.isArray(r.data?.items)) throw new Error('Invalid search response')
        if (!isCurrent()) return
        const found = r.data.items.map(cloudToRow)
        // The server ran out of time and sent what it had: trying again asks for this page.
        const cutShort = r.headers?.['x-omi-list-truncated'] === 'true'
        setSearch((s) => ({
          query: q,
          hits: appendPage(s?.hits ?? [], found),
          nextPage: cutShort ? page : r.data.total_pages > page ? page + 1 : null,
          status: cutShort ? 'error' : 'idle'
        }))
      } catch (e) {
        console.warn('Conversation search failed:', (e as Error).message)
        if (isCurrent()) setSearch((s) => s && { ...s, status: 'error' })
      }
    },
    [dateRange]
  )

  const searchText = query.trim()
  useEffect(() => {
    // The previous query's answer must not land under the new one.
    searchGenRef.current += 1
    if (!searchText) return
    const id = setTimeout(() => void runSearch(searchText, 1), SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(id)
  }, [searchText, runSearch])
  // Until the debounced request starts, `search` still belongs to the text before.
  const activeSearch = searchText && search?.query === searchText ? search : null

  // Leaving the panel must invalidate in-flight loadAll commits so a fetch that
  // started while visible cannot publish/setState after the route is hidden.
  useEffect(() => {
    if (!panelIsActive) {
      loadGenRef.current += 1
    }
  }, [panelIsActive])

  // Load folders: cached first (instant paint), then reconcile from the backend.
  useEffect(() => {
    if (!panelIsActive) return
    void loadCachedFolders()
      .then((f) => {
        if (f.length) setFolders(f)
      })
      .catch(() => {})
    void fetchFolders()
      .then(setFolders)
      .catch(() => {})
  }, [panelIsActive])

  // (Re)fetch when the folder/date filter changes. Skip the fetch only on the very
  // first mount when the default view is already warm in the shared cache (instant
  // paint from the useState seed); every filter change after that fetches fresh.
  const didInitRef = useRef(false)
  useEffect(() => {
    if (!panelIsActive) return
    const firstMount = !didInitRef.current
    didInitRef.current = true
    const defaultView = isDefaultView(folderFilter, dateRange)
    // In-session warm cache: skip the fetch entirely (instant paint from the seed).
    if (
      firstMount &&
      !conversationsCache.merge?.settled &&
      conversationsCache.mergeThrough === undefined &&
      defaultView &&
      conversationsCache.loaded &&
      conversationsCache.next !== undefined &&
      (conversationsCache.rows?.length ?? 0) > 0
    ) {
      loadedViewRef.current = { key: viewKey, at: Date.now() }
      // Search needs the local conversations themselves, not only their rows.
      void window.omi.listLocalConversations().then(setLocals, () => {})
      return
    }
    // Cold start with a persisted snapshot already seeded: revalidate WITHOUT the
    // spinner so the cached rows stay on screen. Otherwise show the loading state
    // (a true cold start with no cache, or a filter change — behavior unchanged).
    const haveSnapshot = firstMount && defaultView && (conversationsCache.rows?.length ?? 0) > 0
    // Coming back to the same view (e.g. from a conversation) keeps the pages the person
    // had scrolled through, unless they are old.
    const loaded = loadedViewRef.current
    if (loaded && Date.now() - loaded.at > OLDER_PAGES_MAX_AGE_MS) loadedViewRef.current = null
    void loadAll(!haveSnapshot && loadedViewRef.current?.key !== viewKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- folder/date read once for the first-mount check; loadAll owns the fetch + its own deps
  }, [loadAll, panelIsActive])

  // The continuous-recording host (and session-end) request a cloud re-fetch when
  // the backend publishes a new conversation; re-run the full fetch in place.
  useEffect(() => {
    if (!panelIsActive) return
    return subscribeCloudRefresh(() => {
      void loadAll()
    })
  }, [loadAll, panelIsActive])

  // Live refresh: when the local store changes (e.g. an Omi chat is being saved as
  // it streams), re-read local conversations and merge with the already-loaded
  // cloud rows — no extra cloud fetch — so the list updates in real time.
  useEffect(() => {
    if (!panelIsActive) return
    let cancelled = false
    const unsubscribe = subscribeConversations(() => {
      // The account this refresh belongs to (teardown fires this same channel via
      // invalidateConversationsCache, so guard it too — otherwise a switch would
      // merge A's still-in-state cloud rows and persist them under B).
      const originUid = getCacheUid()
      window.omi
        .listLocalConversations()
        .then((freshLocals) => {
          if (cancelled) return
          if (getCacheUid() !== originUid) {
            // The account changed: nothing of the one before may stay in this list.
            searchGenRef.current += 1
            setSearch(null)
            setQuery('')
            setMerge(null)
            loadedViewRef.current = null
            commitRows([], undefined)
            void loadAll(true)
            return
          }
          setLocals(freshLocals)
          const cloud = rowsRef.current.filter(isLoadedCloudRow)
          commitRows(mergeRows(cloud, freshLocals, suppressedIdsRef.current), nextRef.current)
          setLoading(false)
        })
        .catch((e) => console.error('Live local refresh failed:', e))
    })
    return () => {
      cancelled = true
      unsubscribe()
    }
  }, [loadAll, commitRows, panelIsActive])

  // Star, rename, move and delete made here or on a conversation's own page.
  const applyRowChange = useCallback(
    (id: string, change: Partial<ConversationRow> | null): void => {
      if (change === null) {
        suppress([id], true)
        return
      }
      const patch = (list: ConversationRow[]): ConversationRow[] =>
        list.map((r) => (r.id === id ? { ...r, ...change } : r))
      rowsRef.current = patch(rowsRef.current)
      setRows(rowsRef.current)
      setSearch((s) => s && { ...s, hits: patch(s.hits) })
    },
    [suppress]
  )
  useEffect(() => subscribeConversationRowChange(applyRowChange), [applyRowChange])

  // Legacy local-only recordings eligible for backfill; recomputed only when the
  // local set actually changes.
  const unsyncedPast = useMemo(() => backfillCandidates(locals).length, [locals])

  const filters: ConversationFilters = useMemo(
    () => ({ folder: folderFilter, type, query, dateRange }),
    [folderFilter, type, query, dateRange]
  )
  const listed = useMemo(() => {
    const base = searchText
      ? searchRows(searchText, rows, activeSearch?.hits ?? [], locals, localToRow)
      : rows
    const shown = merge ? removeRows(base, merge.ids) : base
    return applyFilters(removeRows(shown, suppressed), { ...filters, query: '' })
  }, [searchText, activeSearch, rows, locals, suppressed, filters, merge])
  // Chats exist only on this computer, so no cloud page can add one.
  const hasOlder = !searchText && type !== 'chat' && !!next
  // Local rows older than the loaded cloud pages wait for those pages: shown now, they
  // would close a gap that the person can't see. After a failure they are all shown.
  const visible = useMemo(() => {
    if (!hasOlder || moreError) return listed
    const oldest = rows.reduce(
      (min, r) => (isLoadedCloudRow(r) ? Math.min(min, r.sortAt) : min),
      Infinity
    )
    return listed.filter((r) => r.source === 'cloud' || r.sortAt >= oldest)
  }, [hasOlder, moreError, listed, rows])
  const searching =
    !!searchText && type !== 'chat' && (!activeSearch || activeSearch.status === 'loading')
  const searchFailed = type !== 'chat' && activeSearch?.status === 'error'
  const hasMoreResults =
    type !== 'chat' && activeSearch?.status === 'idle' && activeSearch.nextPage !== null
  // The number is a total only when nothing is left to read.
  const isTotal =
    type === 'chat' ||
    (searchText ? activeSearch?.status === 'idle' && !hasMoreResults : next === null)

  // Read on when the end of the list comes near the screen. Observing afresh after every
  // page also covers a page that added too little to fill the screen.
  const listEndRef = useRef<HTMLDivElement>(null)
  const canReadOn = hasMoreResults || (hasOlder && !loadingMore && !moreError)
  const nextResults = activeSearch?.nextPage
  useEffect(() => {
    const el = listEndRef.current
    if (!el || !panelIsActive || loading || !canReadOn) return
    const io = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return
        io.disconnect()
        if (hasMoreResults && nextResults) void runSearch(searchText, nextResults)
        else void loadMore()
      },
      { root: el.parentElement, rootMargin: '600px' }
    )
    io.observe(el)
    return () => io.disconnect()
  }, [
    canReadOn,
    hasMoreResults,
    nextResults,
    searchText,
    next,
    loading,
    panelIsActive,
    loadMore,
    runSearch
  ])
  const sections = useMemo(() => groupConversationsByDate(visible), [visible])
  const anyFilter = hasActiveFilters(filters)

  const selectedRows = useMemo(() => visible.filter((r) => selected.has(r.id)), [visible, selected])
  const mergeableCount = mergeableRows(selectedRows).length

  // Manual per-row re-sync of a wedged 'Sync failed' row (resets the attempt cap).
  const handleRetrySync = useCallback((id: string): void => {
    void resyncConversation(id).then((out) => {
      if (out?.status === 'done') refreshCloudConversations()
      invalidateConversationsCache()
    })
  }, [])

  // One-time, user-confirmed backfill of pre-sync local recordings.
  const startBackfill = async (): Promise<void> => {
    if (backfillRunningRef.current) return
    backfillRunningRef.current = true
    setBackfillRunning(true)
    setBackfill({ total: unsyncedPast, synced: 0, failed: 0, capped: false })
    try {
      const result = await runBackfill(locals, (p) => setBackfill({ ...p }))
      setBackfill(result)
      if (result.synced > 0) refreshCloudConversations()
      else void loadAll()
    } catch (e) {
      console.error('Backfill failed:', e)
    } finally {
      backfillRunningRef.current = false
      setBackfillRunning(false)
    }
  }

  // --- Row mutations (optimistic; revert on error) ---

  const patchRow = notifyConversationRowChange

  const handleStar = (row: ConversationRow, next: boolean): void => {
    patchRow(row.id, { starred: next })
    void setConversationStarred(row.id, next).catch(() => {
      patchRow(row.id, { starred: !next }) // revert
    })
  }

  const handleMoveToFolder = (row: ConversationRow, folderId: string | null): void => {
    const prev = row.folderId ?? null
    patchRow(row.id, { folderId })
    void moveConversationToFolder(row.id, folderId)
      .then(() => {
        // Folder counts changed — refresh the strip (light call, cache-backed).
        void fetchFolders().then(setFolders)
      })
      .catch(() => patchRow(row.id, { folderId: prev }))
  }

  const handleRename = (row: ConversationRow, title: string): void => {
    const prev = row.title
    patchRow(row.id, { title })
    const write =
      row.source === 'cloud'
        ? setConversationTitle(row.id, title)
        : window.omi.updateLocalConversationTitle(row.id, title)
    void Promise.resolve(write).catch(() => patchRow(row.id, { title: prev }))
  }

  // --- Delete (5s undo, batched) ---

  // Runs after the 5s undo window. `targets` is the snapshot captured at schedule
  // time — we can't look rows up here because they were optimistically removed.
  const executeDeletion = async (targets: ConversationRow[]): Promise<void> => {
    setDeleting(true)
    let anyCloud = false
    const failed: string[] = []
    for (const row of targets) {
      if (row.pending) continue
      try {
        if (row.source === 'local') await window.omi.deleteLocalConversation(row.id)
        else {
          await deleteCloudConversation(row.id)
          anyCloud = true
        }
      } catch (e) {
        console.error('Delete failed:', row.id, e)
        failed.push(row.id)
      }
    }
    // Still there, so show them again.
    suppress(failed, false)
    setDeleting(false)
    // Trigger the REAL cloud refetch (invalidateConversationsCache() only pokes the
    // local subscriber, which rebuilds cloud rows from prev and never re-reads the
    // cloud — that was the M1 bug). refreshCloudConversations() re-runs the full
    // cloud+local fetch, reconciling both a cloud delete and a local delete.
    if (anyCloud) refreshCloudConversations()
    else invalidateConversationsCache()
  }

  const scheduleDelete = (ids: string[]): void => {
    if (deleting || ids.length === 0) return
    const idSet = new Set(ids)
    // Snapshot the real rows (source + full data) now — needed to delete against the
    // right store later and to restore exactly on Undo. Pending rows aren't deletable.
    const targets = visible.filter((r) => idSet.has(r.id) && !r.pending)
    if (targets.length === 0) return
    const targetIds = targets.map((r) => r.id)
    suppress(targetIds, true) // optimistic removal (M1)
    const timeout = window.setTimeout(() => {
      setPendingDelete(null)
      void executeDeletion(targets)
    }, 5000)
    pendingTimeoutRef.current = timeout
    setPendingDelete({ ids: targetIds, timeout })
    setSelected(new Set())
    setSelectMode(false)
  }

  const undoDelete = (): void => {
    if (pendingTimeoutRef.current) {
      clearTimeout(pendingTimeoutRef.current)
      pendingTimeoutRef.current = null
    }
    if (pendingDelete) suppress(pendingDelete.ids, false)
    setPendingDelete(null)
  }

  // Cancel pending deletes and invalidate outstanding reads on unmount.
  useEffect(() => {
    return () => {
      // A read still in flight must not overwrite the stored rows, which may change now.
      loadGenRef.current += 1
      if (pendingTimeoutRef.current) clearTimeout(pendingTimeoutRef.current)
    }
  }, [])

  // Read the current filters even when the view changed during a job request.
  const reloadAfterMerge = useEffectEvent((job: ConversationMerge, completed = false) => {
    job.settled = true
    if (completed)
      conversationsCache.mergeThrough = Math.min(
        job.through,
        conversationsCache.mergeThrough ?? Infinity
      )
    conversationsCache.loaded = false
    searchGenRef.current++
    setSearch(null)
    if (searchText) void runSearch(searchText, 1)
    // loadAll increments the generation synchronously before its first await.
    void loadAll()
  })

  useEffect(() => {
    if (!merge || merge.settled || !panelIsActive) return
    let cancelled = false
    let timer: number
    const current = (): boolean =>
      !cancelled && conversationsCache.merge === merge && getCacheUid() === merge.uid

    void merge.admission.then((response) => {
      if (!current()) return
      if (!response) {
        conversationsCache.merge = null
        setMerge(null)
        return
      }
      const id = response.job_id
      const poll = async (): Promise<void> => {
        if (!current()) return
        if (!id) {
          // Keep the merge lock across pending reads and navigation. The final
          // attempt reloads the current view even if a legacy merge rolled back.
          if (++merge.legacyPolls >= LEGACY_POLL_LIMIT) return reloadAfterMerge(merge)
          const gone = await legacySourcesGone(merge, current).catch(() => false)
          if (!current()) return
          if (gone) return reloadAfterMerge(merge)
          timer = window.setTimeout(poll, 2200)
          return
        }
        try {
          const { data } = await omiApi.get<MergeJobStatusResponse>(
            '/v1/conversations/merge/' + encodeURIComponent(id),
            NO_RETRY
          )
          if (!current()) return
          if (data.terminal) return reloadAfterMerge(merge, data.state === 'completed')
        } catch (error) {
          if (!current()) return
          // An expired job has no outcome to poll. The list is authoritative.
          if ((error as { response?: { status: number } }).response?.status === 404)
            return reloadAfterMerge(merge)
        }
        timer = window.setTimeout(poll, 2200)
      }
      timer = window.setTimeout(poll, 2200)
    })
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [merge, panelIsActive])

  const handleMergeConfirmed = async (): Promise<void> => {
    const targets = mergeableRows(selectedRows)
    const ids = targets.map((r) => r.id)
    setMergeOpen(false)
    setSelected(new Set())
    setSelectMode(false)
    if (ids.length < 2 || conversationsCache.merge) return
    const job = {
      uid: getCacheUid(),
      ids,
      through: Math.min(...targets.map((r) => r.sortAt)),
      admission: mergeConversations(ids).catch(() => null),
      legacyPolls: 0,
      settled: false
    }
    conversationsCache.merge = job
    setMerge(job)
  }

  // --- Folder dialog callbacks ---

  const onFolderSaved = (): void => {
    setFolderDialog(null)
    void fetchFolders().then(setFolders)
  }
  const onFolderDeleted = (id: string): void => {
    setFolderDialog(null)
    if (folderFilter.kind === 'folder' && folderFilter.id === id) setFolderFilter({ kind: 'all' })
    void fetchFolders().then(setFolders)
    // The server unfiles the conversations that were in it.
    for (const r of rowsRef.current) if (r.folderId === id) patchRow(r.id, { folderId: null })
    refreshCloudConversations()
  }

  const clearAllFilters = (): void => {
    setFolderFilter({ kind: 'all' })
    setType('all')
    setQuery('')
    setDateRange(NO_DATE_RANGE)
  }

  const allVisibleSelected = visible.length > 0 && selectedRows.length === visible.length
  const cloudFailed = searchText ? searchFailed : moreError || (!!error && rows.length === 0)

  const retry = (): void => {
    if (searchText) void runSearch(searchText, activeSearch?.nextPage ?? 1)
    else if (next) void loadMore()
    else void loadAll(true)
  }
  const retryButton = (
    <button
      onClick={retry}
      className="shrink-0 text-sm font-semibold text-white transition-colors hover:text-white/70"
    >
      Try again
    </button>
  )

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Conversations"
        subtitle={
          loading
            ? 'Loading…'
            : visible.length === 0 && !isTotal
              ? cloudFailed
                ? 'Unavailable'
                : 'Loading…'
              : `${visible.length}${isTotal ? '' : '+'} conversation${visible.length === 1 && isTotal ? '' : 's'}`
        }
        actions={
          <button
            onClick={() => navigate('/conversations/live')}
            className="btn-record flex items-center gap-2"
            title="Start a live conversation"
          >
            <Mic className="h-4 w-4" />
            New
          </button>
        }
      />

      {/* Search + type filter + date + select */}
      <div className="flex items-center gap-2 px-6 pb-3 lg:px-10">
        <div className="surface-panel flex flex-1 items-center gap-2 px-4 py-2.5">
          <Search className="h-4 w-4 text-white/45" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search conversations…"
            className="flex-1 border-0 bg-transparent text-sm text-white placeholder:text-white/40 focus:outline-none focus:ring-0"
          />
          {query && (
            <button onClick={() => setQuery('')} className="text-xs text-white/45 hover:text-white">
              Clear
            </button>
          )}
        </div>

        <div className="surface-panel flex items-center gap-1 p-1">
          {TYPE_TABS.map(({ value, label, icon: Icon }) => (
            <button
              key={value}
              onClick={() => setType(value)}
              className={`flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-all duration-200 ${
                type === value
                  ? 'bg-white/15 text-white'
                  : 'text-white/55 hover:bg-white/5 hover:text-white/80'
              }`}
            >
              {Icon && <Icon className="h-3.5 w-3.5" />}
              {label}
            </button>
          ))}
        </div>

        <DateFilterButton dateRange={dateRange} onChange={setDateRange} />

        <button
          onClick={() => {
            setSelectMode((o) => !o)
            if (selectMode) setSelected(new Set())
          }}
          className={`surface-panel flex items-center gap-2 px-4 py-2.5 text-sm transition-colors duration-200 ${
            selectMode ? 'text-white' : 'text-white/55 hover:text-white/80'
          }`}
          title="Select conversations"
        >
          <CheckSquare className="h-4 w-4" />
          <span className="hidden sm:inline">{selectMode ? 'Done' : 'Select'}</span>
        </button>
      </div>

      {/* Folder tabs */}
      <FolderTabsStrip
        folders={folders}
        selected={folderFilter}
        onSelect={setFolderFilter}
        onCreate={() => setFolderDialog({})}
        onEditFolder={(f) => setFolderDialog({ folder: f })}
      />

      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-6 lg:px-10 lg:py-8">
        {/* Ordinary revalidation stays quiet over cached rows. A merge recovery
            needs a fresh list even if other conversations are visible. */}
        {error && (merge?.settled || !rows.some(isLoadedCloudRow)) && (
          <div className="surface-panel mb-5 px-4 py-3 text-sm text-white/60">
            {merge?.settled
              ? 'Could not refresh conversations after merge. Retrying…'
              : `Cloud conversations: ${error.message}`}
          </div>
        )}
        {(unsyncedPast > 0 || backfillRunning) && (
          <div className="surface-panel mx-auto mb-5 flex max-w-5xl items-center justify-between gap-3 px-4 py-3">
            <span className="text-sm text-white/60">
              {backfillRunning && backfill
                ? `Syncing past recordings… ${backfill.synced + backfill.failed}/${backfill.total}`
                : `${unsyncedPast} past recording${unsyncedPast === 1 ? ' is' : 's are'} only on this device`}
              {!backfillRunning && backfill?.capped && (
                <span className="text-white/40"> · hourly sync limit reached, run again later</span>
              )}
            </span>
            {!backfillRunning && (
              <button
                onClick={() => void startBackfill()}
                className="shrink-0 text-sm font-semibold text-white transition-colors hover:text-white/70"
              >
                Sync past recordings
              </button>
            )}
          </div>
        )}
        {loading && (
          <ul className="mx-auto max-w-5xl space-y-2.5">
            {Array.from({ length: 6 }).map((_, i) => (
              <ConversationSkeleton key={i} />
            ))}
          </ul>
        )}
        {searchFailed && visible.length > 0 && (
          <div className="glass-subtle mx-auto mb-5 flex max-w-5xl items-center justify-between gap-3 px-4 py-2.5 text-xs text-white/55">
            <span>
              {activeSearch.hits.length > 0
                ? 'Could not load more results.'
                : 'Showing local results — search is temporarily unavailable.'}
            </span>
            {retryButton}
          </div>
        )}
        {!loading && visible.length === 0 && cloudFailed && (
          <EmptyState
            icon={GanttChartSquare}
            title={searchText ? 'Could not search conversations' : 'Could not load conversations'}
            description="Check your connection and try again."
            action={retryButton}
          />
        )}
        {!loading &&
          visible.length === 0 &&
          !cloudFailed &&
          !searching &&
          !canReadOn &&
          !loadingMore && (
            <EmptyState
              icon={GanttChartSquare}
              title={anyFilter ? 'No matching conversations' : 'No conversations yet'}
              description={
                anyFilter
                  ? 'Try a different search or filter.'
                  : 'Start a recording to capture audio and screen context. Your conversations will appear here.'
              }
              action={
                anyFilter ? (
                  <button onClick={clearAllFilters} className="btn-ghost">
                    Clear filters
                  </button>
                ) : (
                  <Link to="/home" className="btn-record">
                    <Mic className="h-4 w-4" />
                    Start recording
                  </Link>
                )
              }
            />
          )}
        {!loading && visible.length > 0 && (
          <div className="mx-auto max-w-5xl space-y-6">
            {sections.map((section) => (
              <section key={section.key}>
                <h2 className="section-label mb-2.5 px-1">{section.label}</h2>
                <ul className="space-y-2">
                  {section.rows.map((r) => (
                    <li key={r.id}>
                      <ConversationListRow
                        row={r}
                        folders={folders}
                        selectMode={selectMode}
                        selected={selected.has(r.id)}
                        onToggleSelect={(id) =>
                          setSelected((s) => {
                            const next = new Set(s)
                            if (next.has(id)) next.delete(id)
                            else next.add(id)
                            return next
                          })
                        }
                        onStar={handleStar}
                        onMoveToFolder={handleMoveToFolder}
                        onRename={handleRename}
                        onDelete={(row) => scheduleDelete([row.id])}
                        onRetrySync={handleRetrySync}
                      />
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        )}
        {moreError && hasOlder && visible.length > 0 && (
          <div className="glass-subtle mx-auto mt-5 flex max-w-5xl items-center justify-between gap-3 px-4 py-2.5 text-xs text-white/55">
            <span>Could not load older conversations.</span>
            {retryButton}
          </div>
        )}
        {!loading && (searching || (hasOlder && loadingMore)) && (
          <div className="flex items-center justify-center gap-2 py-10 text-sm text-white/45">
            <Loader2 className="h-4 w-4 animate-spin" />
            {searching ? 'Searching…' : 'Loading older conversations…'}
          </div>
        )}
        <div ref={listEndRef} />
      </div>

      {selectMode && (
        <SelectionActionBar
          selectedCount={selectedRows.length}
          mergeableCount={mergeableCount}
          merging={!!merge}
          allSelected={allVisibleSelected}
          onToggleSelectAll={() =>
            setSelected(allVisibleSelected ? new Set() : new Set(visible.map((r) => r.id)))
          }
          onMerge={() => setMergeOpen(true)}
          onDelete={() => scheduleDelete(selectedRows.map((r) => r.id))}
          deleting={deleting}
        />
      )}

      {pendingDelete && (
        <div className="glass-strong mx-6 mb-4 flex items-center justify-between rounded-2xl px-4 py-3 lg:mx-10">
          <span className="text-sm text-white/80">
            {pendingDelete.ids.length} conversation{pendingDelete.ids.length !== 1 ? 's' : ''} will
            be deleted in 5s
          </span>
          <button
            onClick={undoDelete}
            className="text-sm font-semibold text-white transition-colors hover:text-white/70"
          >
            Undo
          </button>
        </div>
      )}

      {folderDialog && (
        <FolderDialog
          folder={folderDialog.folder}
          onClose={() => setFolderDialog(null)}
          onSaved={onFolderSaved}
          onDeleted={onFolderDeleted}
        />
      )}

      {mergeOpen && (
        <MergeConfirmDialog
          count={mergeableCount}
          onCancel={() => setMergeOpen(false)}
          onConfirm={handleMergeConfirmed}
        />
      )}
    </div>
  )
}
