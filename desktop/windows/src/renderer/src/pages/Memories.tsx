import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Brain, Plus, Loader2, CheckSquare, Trash2, X, Search, Maximize2 } from 'lucide-react'
import { useMemories, type Memory } from '../hooks/useMemories'
import { useOwnFields } from '../hooks/useOwnFields'
import { PageHeader } from '../components/layout/PageHeader'
import { EmptyState } from '../components/ui/EmptyState'
import { BrainGraph } from '../components/graph/LazyBrainGraph'
import { capGraph, DEFAULT_NODE_CAP } from '../lib/graphDisplay'
import { useMemoryGraph } from '../hooks/useMemoryGraph'
import { toast } from '../lib/toast'
import { fetchAllMemories, deleteMemoriesPaced } from '../lib/memoriesBulk'
import {
  categoryOf,
  filterMemories,
  MEMORY_CATEGORIES,
  type MemoryCategory,
  type MemoryLayerFilter
} from '../lib/memoryFilters'
import { MemoryCard } from '../components/memories/MemoryCard'
import { MemoryFilterBar } from '../components/memories/MemoryFilterBar'
import { MemoryDetailSheet } from '../components/memories/MemoryDetailSheet'
import { UndoDeleteToast } from '../components/memories/UndoDeleteToast'
import { auth } from '../lib/firebase'
import { captureSession, onAccountChange } from '../lib/ownerGuard'
import { useThrottledWindowFocus } from '../lib/focusRefetch'

// Cap how many cards render at once so a multi-thousand list stays responsive;
// filtering/selection still operate on the full (filtered) set, not just what's
// rendered.
const RENDER_CAP = 400

const ACCOUNT_NOT_READY = 'Your account is still being set up. Try again in a moment.'

const emptyCategorySet = (): Set<MemoryCategory> => new Set<MemoryCategory>()

export function Memories(): React.JSX.Element {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const {
    memories,
    loading,
    error,
    canonicalLifecycleExposed,
    createMemory,
    editMemory,
    setMemoryVisibility,
    deleteMemory,
    refresh
  } = useMemories()
  // Pass the live memories so the brain map scopes the server KG to entities
  // that reference a memory you actually have (no account-wide bloat / phantoms),
  // drops the layer when empty, and refetches on add/delete.
  const { graph: brainGraph, centerNodeId, loading: graphLoading } = useMemoryGraph(memories)
  // The inline preview card decluttered to match the full-screen viewer's resting
  // look: the same DEFAULT_NODE_CAP most-connected nodes (edges pruned to that set)
  // and declutter labels. Without this the card rendered the whole graph with every
  // node named — an unreadable wall of overlapping text at a real-account's ~188
  // nodes. The card is non-interactive (no hover/select), so declutter shows the
  // top-K hubs' labels only; the full-screen map is one click away for everything.
  const previewGraph = useMemo(
    () => capGraph(brainGraph, DEFAULT_NODE_CAP, centerNodeId),
    [brainGraph, centerNodeId]
  )
  // Reveal the map only once the graph has actually PAINTED ITS FINAL FORM — not
  // when the data resolved, and not when the WebGL renderer was created. The gate:
  //
  //  - presentable: BrainGraph rendered a frame containing the real laid-out graph
  //    (onPresentable). This is the load-bearing fix. Revealing on canvas creation
  //    (onReady/onCreated) instead uncovered the raw warmup — the renderer exists
  //    but has drawn nothing, so the crossfade exposed the origin placeholder dot,
  //    a blank/black card, and the fly-in's first frames. On the warm/cached path
  //    onReady fires almost immediately, so the loader hid before ANY content was
  //    on screen (Chris: "no loader → dot → flashes → blackout → then the fly-in").
  //    Gating on the first CONTENT frame means the first thing ever visible is the
  //    graph doing its entry animation, nothing before it.
  //  - showFinalGraph gates whether the canvas is MOUNTED AT ALL: no BrainGraph
  //    until the data has settled (memory list + onboarding floor + server KG, via
  //    useMemoryGraph.loading). So there is no live WebGL context during the loader
  //    phase — nothing to throw transiently on a flaky GPU and force a reveal over a
  //    black canvas — and the sim lays out (and flies in) the final set exactly
  //    once, never an intermediate.
  //
  // revealForced is the bounded fallback so the loader can't latch forever: if the
  // lazy 3D chunk fails to load, or the GPU can't make a context, there is no
  // render loop to fire onPresentable — BrainGraph's static fallback fires it
  // directly, but as a belt-and-suspenders we also force the reveal on a timer.
  // Kept generous so a slow-but-succeeding load is never pre-empted with a
  // not-yet-painted view: 10s once the data has settled (only the paint is
  // outstanding), 15s before then (a slow fetch is legitimate).
  const hasGraph = brainGraph.nodes.length > 0
  const [presentable, setPresentable] = useState(false)
  const [revealForced, setRevealForced] = useState(false)
  // dataLoading is monotonic (each source flips true→false once and never back —
  // revalidation/refetch don't re-raise it), so `settled` needs no latch.
  const dataLoading = loading || graphLoading
  const settled = !dataLoading
  useEffect(() => {
    if (presentable || revealForced || !hasGraph) return
    // Long, last-resort only: normally `presentable` fires first — on the first
    // painted content frame, or immediately via the fallback paths if the chunk /
    // GPU is dead. This just guarantees the loader can't latch forever if the data
    // never settles (before-settled) or nothing ever paints (after-settled). Kept
    // generous so a slow-but-succeeding load (lazy chunk fetch + ~1s layout can run
    // several seconds after settle) is never pre-empted with a not-yet-painted view.
    const t = setTimeout(() => setRevealForced(true), settled ? 10000 : 15000)
    return () => clearTimeout(t)
  }, [presentable, revealForced, hasGraph, settled])
  const graphReady = presentable || revealForced
  // Mount the canvas (and feed the final graph) once we're ready to show it — data
  // settled, or the fallback forced the reveal. Before that the canvas isn't mounted
  // at all (see above), so the loader has no live GL context behind it.
  const showFinalGraph = settled || revealForced

  // Mount the preview's WebGL canvas for as long as the Memories route is active,
  // and tear it down only after the user has been away for a sustained window (to
  // free the GL context — the intent of BrainGraph's own pauseWhenHidden). We gate
  // this on the RELIABLE route signal rather than pauseWhenHidden's size heuristic:
  // the graph's ~1s synchronous initial layout momentarily collapses the host to
  // 0×0 with NO tab switch, and the size heuristic mistook that for a hide, tearing
  // the canvas down mid-load — the loader flashed back and the whole graph
  // re-animated. useLocation never reports that spurious transition (the route
  // stays /memories throughout), so the canvas stays put while you are on the tab.
  const previewRouteActive = pathname === '/memories'
  const [mountPreview, setMountPreview] = useState(previewRouteActive)
  useEffect(() => {
    if (previewRouteActive) {
      // Sync the canvas mount to the active route: it must be present whenever the
      // tab is shown (incl. re-entry after a prior tear-down). Deliberate
      // state-from-props sync, not a cascading-render smell.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setMountPreview(true)
      return
    }
    const t = setTimeout(() => setMountPreview(false), 5000)
    return () => clearTimeout(t)
  }, [previewRouteActive])

  // Reset `presentable` whenever the canvas is actually torn down — the route
  // teardown above, or the card's hasGraph gate dropping it — so a later remount
  // re-earns its first-content-frame instead of us crossfading over a fresh,
  // not-yet-painted canvas (stale presentable=true → the exact blank flash this
  // fix removes). The cleanup runs on the unmount transition; body sets no state.
  useEffect(() => {
    if (!(mountPreview && showFinalGraph)) return
    return () => setPresentable(false)
  }, [mountPreview, showFinalGraph])

  // Revalidate when the window regains focus, so memories the backend distilled
  // from new conversations during the session show up on return without an app
  // relaunch (mirrors QuickGoalsWidget / HomeGoalsChips focus-refetch). refresh()
  // swaps the list in place with no spinner, so this isn't a jarring reload; the
  // loading guard skips a redundant fetch while the initial load is still in
  // flight, and auth.currentUser skips it during a sign-out transition.
  // Throttled: this refresh is a full `/v3/memories` page-through and the listener is
  // live even while the user is on another tab, so an unthrottled one made every
  // alt-tab re-paginate the whole collection. See lib/focusRefetch.ts.
  useThrottledWindowFocus(() => {
    if (auth.currentUser && !loading) void refresh().catch(() => {})
  })

  // Compose (add memory).
  const [composing, setComposing] = useState(false)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)

  // Default-mode filters.
  const [search, setSearch] = useState('')
  const [categories, setCategories] = useState<Set<MemoryCategory>>(emptyCategorySet)
  const [layer, setLayer] = useState<MemoryLayerFilter>('default')

  // Detail sheet + per-memory mutation busy flags.
  // The open sheet keeps the session it was opened in: its buttons act for no other.
  const [detail, setDetail] = useState<{ memory: Memory; sameOwner: () => boolean } | null>(null)
  const openDetail = useCallback(
    (memory: Memory) => setDetail({ memory, sameOwner: captureSession() }),
    []
  )
  const [togglingVis, setTogglingVis] = useState(false)

  // Undo-delete: a deleted memory is hidden locally and the server DELETE is
  // held for a countdown window. Committing (timeout or explicit dismiss) fires
  // the real delete; undo just clears the pending state. Only one delete is
  // pending at a time — starting a second commits the first immediately. It keeps
  // the account that clicked delete, and is never sent for anyone else.
  const [pendingDelete, setPendingDelete] = useState<{
    memory: Memory
    sameOwner: () => boolean
  } | null>(null)
  // Ids whose server delete has already been committed, so a given memory fires
  // DELETE /v3/memories/<id> at most once. Guards two double-fire paths: the
  // undo toast's countdown elapsing within ~100ms of the user clicking its X
  // (both call onCommit), and StrictMode double-invoking dev code. Cleared on
  // failure so a failed delete can still be retried.
  const committedDeleteIds = useRef<Set<string>>(new Set())

  // Manage mode: load ALL memories, multi-select, and delete the selection.
  const [manage, setManage] = useState(false)
  const [all, setAll] = useState<Memory[] | null>(null)
  // The account `all` was loaded for. A selection made in it counts for no other sign-in.
  const allOwner = useRef<() => boolean>(() => false)
  const [loadingAll, setLoadingAll] = useState(false)
  const [manageFilter, setManageFilter] = useState('')
  // By id, each with the row as it was when it was ticked: that text is what may be deleted,
  // whatever the list shows later.
  const [selected, setSelected] = useState<Map<string, Memory>>(new Map())
  // Counts the loads of `all`, so that a slow one is dropped after Done or a newer Select.
  const allLoad = useRef(0)
  const [deleting, setDeleting] = useState(false)
  const [tally, setTally] = useState({ deleted: 0, failed: 0, changed: 0, unclear: 0 })
  const stopRef = useRef({ stop: false }).current
  // Leaving the page ends a run, because its Stop button is out of sight then. Other tabs
  // only hide this page, so the route counts too. Set until the next confirmed run.
  const leftPage = useRef(false)
  useEffect(
    () => () => {
      leftPage.current = true
    },
    [pathname]
  )

  // Whatever is open, ticked or waiting for Undo belongs to the account it was chosen in.
  // A sign-out or another account drops it, also when the same person comes back.
  useEffect(
    () =>
      onAccountChange(() => {
        setPendingDelete(null)
        committedDeleteIds.current.clear()
        setSaving(false)
        setDetail(null)
        setTogglingVis(false)
        setSearch('')
        setCategories(emptyCategorySet())
        setLayer('default')
        setManage(false)
        setManageFilter('')
        setAll(null)
        allLoad.current++
        setLoadingAll(false)
        setSelected(new Map())
        setDeleting(false)
      }),
    []
  )

  const closeCompose = (): void => {
    setComposing(false)
    setDraft('')
  }
  const ownDraft = useOwnFields(closeCompose)

  const save = async (): Promise<void> => {
    const text = draft.trim()
    if (!text || saving) return
    const sameOwner = ownDraft()
    if (!sameOwner) return
    setSaving(true)
    try {
      await createMemory(text, { category: 'manual' }, sameOwner)
      if (!sameOwner()) return
      toast('Memory created', { tone: 'info' })
      closeCompose()
    } catch (e) {
      if (!sameOwner()) return
      toast('Could not create memory', { tone: 'error', body: (e as Error).message })
    } finally {
      if (sameOwner()) setSaving(false)
    }
  }

  // Reflect a change in the open sheet without a refetch — otherwise the sheet keeps
  // rendering the stale memory and the change looks like it reverted.
  const changeDetail = (id: string, change: Partial<Memory>): void =>
    setDetail((cur) =>
      cur?.memory.id === id ? { ...cur, memory: { ...cur.memory, ...change } } : cur
    )

  const onEdit = async (id: string, content: string, sameOwner: () => boolean): Promise<void> => {
    const ready = sameOwner()
    try {
      if (!ready) throw new Error(ACCOUNT_NOT_READY)
      await editMemory(id, content, sameOwner)
      if (sameOwner()) changeDetail(id, { content })
    } catch (e) {
      if (!ready || sameOwner())
        toast('Could not update memory', { tone: 'error', body: (e as Error).message })
      throw e
    }
  }

  const onToggleVisibility = async (m: Memory, sameOwner: () => boolean): Promise<void> => {
    if (togglingVis) return
    if (!sameOwner()) {
      toast('Could not change visibility', { tone: 'error', body: ACCOUNT_NOT_READY })
      return
    }
    setTogglingVis(true)
    const visibility = m.visibility === 'public' ? 'private' : 'public'
    try {
      await setMemoryVisibility(m.id, visibility, sameOwner)
      if (sameOwner()) changeDetail(m.id, { visibility })
    } catch (e) {
      if (!sameOwner()) return
      toast('Could not change visibility', { tone: 'error', body: (e as Error).message })
    } finally {
      if (sameOwner()) setTogglingVis(false)
    }
  }

  // Commit a held delete to the server. Idempotent per id (see
  // committedDeleteIds). Clears the pending slot if it still points at this
  // memory. Without a confirmed delete the row comes back (see deleteMemory), a toast
  // says why, and the id is released so the delete can be tried again.
  const commitDelete = async (m: Memory, sameOwner: () => boolean): Promise<void> => {
    if (!sameOwner()) return
    if (committedDeleteIds.current.has(m.id)) return
    committedDeleteIds.current.add(m.id)
    setPendingDelete((cur) => (cur?.memory.id === m.id ? null : cur))
    const { outcome, reason } = await deleteMemory(m, sameOwner)
    if (outcome === 'deleted' || !sameOwner()) return
    committedDeleteIds.current.delete(m.id)
    if (outcome === 'changed')
      toast('Memory not deleted', { tone: 'warn', body: 'It had changed or was already gone.' })
    else if (outcome === 'unclear')
      toast('Could not confirm the deletion', {
        tone: 'warn',
        body: 'There was no clear answer. The memory may have been deleted.'
      })
    else toast('Could not delete memory', { tone: 'error', body: reason })
  }

  const requestDelete = (m: Memory, sameOwner: () => boolean): void => {
    setDetail(null)
    if (!sameOwner()) {
      toast('Could not delete memory', { tone: 'error', body: ACCOUNT_NOT_READY })
      return
    }
    // Starting a new delete commits any already-pending one right away. Commit
    // OUTSIDE the state updater — an updater must be pure, and StrictMode
    // double-invokes it in dev, which would fire the delete twice.
    if (pendingDelete && pendingDelete.memory.id !== m.id)
      void commitDelete(pendingDelete.memory, pendingDelete.sameOwner)
    setPendingDelete({ memory: m, sameOwner })
  }

  const undoDelete = (): void => setPendingDelete(null)

  const enterManage = async (): Promise<void> => {
    if (all === null) {
      const sameOwner = captureSession()
      if (!sameOwner()) {
        toast('Could not load all memories', { tone: 'error', body: ACCOUNT_NOT_READY })
        return
      }
      const load = ++allLoad.current
      setManage(true)
      setLoadingAll(true)
      try {
        const list = await fetchAllMemories({ canSend: sameOwner })
        if (load !== allLoad.current || !sameOwner()) return
        allOwner.current = sameOwner
        setAll(list)
      } catch (e) {
        if (load !== allLoad.current || !sameOwner()) return
        toast('Could not load all memories', { tone: 'error', body: (e as Error).message })
      } finally {
        if (load === allLoad.current) setLoadingAll(false)
      }
    } else setManage(true)
  }

  const exitManage = (): void => {
    setManage(false)
    allLoad.current++
    setLoadingAll(false)
    setSelected(new Map())
    setManageFilter('')
  }

  // Default-mode derived lists. Hide the memory whose delete is counting down so
  // the undo window feels immediate.
  const visibleBase = useMemo(
    () => (pendingDelete ? memories.filter((m) => m.id !== pendingDelete.memory.id) : memories),
    [memories, pendingDelete]
  )
  // Category counts reflect the current search + layer (but not the category
  // selection itself), so the popover shows how many memories each category
  // would add.
  const categoryCounts = useMemo(() => {
    const afterSearchLayer = filterMemories(visibleBase, {
      search,
      categories: emptyCategorySet(),
      layer,
      thisDeviceOnly: false
    })
    const counts = Object.fromEntries(MEMORY_CATEGORIES.map((c) => [c, 0])) as Record<
      MemoryCategory,
      number
    >
    for (const m of afterSearchLayer) counts[categoryOf(m)]++
    return counts
  }, [visibleBase, search, layer])

  const filtered = useMemo(
    () => filterMemories(visibleBase, { search, categories, layer, thisDeviceOnly: false }),
    [visibleBase, search, categories, layer]
  )
  const rendered = filtered.slice(0, RENDER_CAP)
  const hasActiveFilters = search.trim().length > 0 || categories.size > 0 || layer !== 'default'

  const clearFilters = (): void => {
    setSearch('')
    setCategories(emptyCategorySet())
    setLayer('default')
  }

  const toggleCategory = (c: MemoryCategory): void =>
    setCategories((s) => {
      const n = new Set(s)
      if (n.has(c)) n.delete(c)
      else n.add(c)
      return n
    })

  // Manage-mode derived list + selection.
  const manageSource = all ?? []
  const mq = manageFilter.trim().toLowerCase()
  const manageFiltered = mq
    ? manageSource.filter((m) => m.content?.toLowerCase().includes(mq))
    : manageSource
  const manageRendered = manageFiltered.slice(0, RENDER_CAP)

  const toggleSel = (m: Memory): void =>
    setSelected((s) => {
      const n = new Map(s)
      if (!n.delete(m.id)) n.set(m.id, m)
      return n
    })
  const selectAllFiltered = (): void => setSelected(new Map(manageFiltered.map((m) => [m.id, m])))
  const clearSel = (): void => setSelected(new Map())

  const deleteSelected = async (): Promise<void> => {
    const sameOwner = allOwner.current
    if (selected.size === 0 || deleting || !sameOwner()) return
    if (
      !window.confirm(
        `Delete ${selected.size} selected ${selected.size === 1 ? 'memory' : 'memories'}? We check each memory again and skip it if its text differs from what you selected. Edits after that check can still be deleted. Stop or leave this page to prevent further delete requests for this selection. A request already sent may finish. If you only close the window, deleting goes on in the background. This cannot be undone.`
      )
    )
      return
    setDeleting(true)
    stopRef.stop = false
    leftPage.current = false
    setTally({ deleted: 0, failed: 0, changed: 0, unclear: 0 })
    const picked = [...selected.values()]
    const res = await deleteMemoriesPaced(
      picked,
      (id, outcome, t, now) => {
        setTally(t)
        if (outcome === 'failed' || outcome === 'unclear' || !sameOwner()) return
        const stays = outcome === 'changed' && now ? [now] : []
        setAll((prev) => (prev ?? []).flatMap((m) => (m.id === id ? stays : [m])))
        setSelected((s) => {
          const n = new Map(s)
          n.delete(id)
          return n
        })
      },
      () => stopRef.stop || leftPage.current || !sameOwner()
    )
    if (sameOwner()) setDeleting(false)
    const untouched = picked.length - res.deleted - res.failed - res.changed - res.unclear
    const ended = !sameOwner()
      ? ', the account was signed out or changed'
      : stopRef.stop
        ? ', you stopped'
        : leftPage.current
          ? ', you left the page'
          : ''
    const body = [
      res.unclear && `${res.unclear} may have been deleted, there was no clear answer.`,
      res.failed && `${res.failed} failed.`,
      res.changed && `${res.changed} had changed or were already gone.`,
      untouched && `${untouched} not tried${ended}.`,
      res.firstError && `Reason: ${res.firstError}`
    ]
      .filter(Boolean)
      .join(' ')
    const title = res.deleted
      ? `Deleted ${res.deleted} of ${picked.length}`
      : res.unclear
        ? 'No deletion was confirmed'
        : 'Nothing was deleted'
    toast(title, {
      tone: res.firstError || res.unclear ? 'warn' : body ? 'info' : 'success',
      body: body || undefined,
      duration: body ? 10_000 : undefined
    })
    if (!sameOwner()) return
    try {
      await refresh(sameOwner)
    } catch (e) {
      toast('Could not reload your memories', { tone: 'error', body: (e as Error).message })
    }
  }

  const headerCount = manage
    ? loadingAll
      ? 'Loading all…'
      : `${manageFiltered.length} shown${selected.size ? ` · ${selected.size} selected` : ''}`
    : loading
      ? 'Loading…'
      : `${memories.length} memor${memories.length === 1 ? 'y' : 'ies'}`

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Memories"
        subtitle={headerCount}
        actions={
          manage ? (
            <button onClick={exitManage} className="btn-ghost px-3 py-2" disabled={deleting}>
              <X className="h-4 w-4" />
              Done
            </button>
          ) : (
            <div className="flex items-center gap-2">
              <button
                onClick={enterManage}
                className="btn-ghost px-3 py-2"
                title="Select & delete memories"
              >
                <CheckSquare className="h-4 w-4" />
                Select
              </button>
              <button
                onClick={() => setComposing((c) => !c)}
                className="btn-primary px-3 py-2"
                title="Add a memory"
              >
                <Plus className="h-4 w-4" />
                New
              </button>
            </div>
          )
        }
      />

      {/* Default-mode filter bar */}
      {!manage && (
        <div className="border-b border-white/5 px-6 py-3 lg:px-10">
          <MemoryFilterBar
            search={search}
            onSearchChange={setSearch}
            categories={categories}
            onToggleCategory={toggleCategory}
            onClearCategories={() => setCategories(emptyCategorySet())}
            categoryCounts={categoryCounts}
            layerExposed={canonicalLifecycleExposed}
            layer={layer}
            onLayerChange={setLayer}
          />
        </div>
      )}

      {/* Manage-mode toolbar */}
      {manage && (
        <div className="flex flex-wrap items-center gap-2 border-b border-white/5 px-6 py-3 lg:px-10">
          <input
            value={manageFilter}
            onChange={(e) => setManageFilter(e.target.value)}
            placeholder="Filter by text…"
            className="input-field max-w-xs flex-1 py-1.5 text-sm"
          />
          <button
            onClick={selectAllFiltered}
            className="btn-ghost px-3 py-1.5 text-sm"
            disabled={deleting}
          >
            Select all {mq ? 'matching' : ''} ({manageFiltered.length})
          </button>
          <button
            onClick={clearSel}
            className="btn-ghost px-3 py-1.5 text-sm"
            disabled={deleting || !selected.size}
          >
            Clear
          </button>
          <div className="ml-auto flex items-center gap-2">
            {deleting && (
              <>
                <span className="text-sm text-text-tertiary">
                  Deleting {tally.deleted}/{selected.size + tally.deleted}…
                </span>
                <button
                  onClick={() => (stopRef.stop = true)}
                  className="btn-ghost px-3 py-1.5 text-sm"
                >
                  Stop
                </button>
              </>
            )}
            <button
              onClick={deleteSelected}
              disabled={deleting || selected.size === 0}
              className="btn-primary px-4 py-1.5 text-sm disabled:opacity-40"
            >
              {deleting ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Trash2 className="h-4 w-4" />
              )}
              Delete selected ({selected.size})
            </button>
          </div>
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-6 py-6 lg:px-10 lg:py-8">
        {/* Silent revalidation: only surface the error when there's nothing cached
            to show. A failed revalidation over already-visible memories (offline
            cold start) stays quiet — the last-known list is on screen. */}
        {error && memories.length === 0 && (
          <div className="glass-subtle mb-5 px-4 py-3 text-sm text-white/60">
            Failed to load memories: {error}
          </div>
        )}

        {!manage && hasGraph && (
          <div className="mx-auto mb-6 max-w-4xl">
            {/* Flat background (no .glass backdrop-filter): layering a WebGL
                canvas over a blurred surface forces the compositor to re-blend
                the graph on every unrelated UI repaint, pinning GPU at 50-60%.
                Keeps the card look via a solid tint + hairline border. */}
            <div className="relative h-80 overflow-hidden rounded-2xl border border-white/[0.08] bg-black/40 p-0">
              <div
                className={`absolute inset-0 flex flex-col items-center justify-center gap-3 transition-opacity duration-500 ${
                  graphReady ? 'pointer-events-none opacity-0' : 'opacity-100'
                }`}
                aria-hidden={graphReady}
              >
                <div className="flex items-center gap-2">
                  {[0, 1, 2, 3, 4].map((i) => (
                    <span
                      key={i}
                      className="h-2.5 w-2.5 animate-pulse rounded-full bg-white/15"
                      style={{ animationDelay: `${i * 150}ms` }}
                    />
                  ))}
                </div>
                <p className="text-xs text-white/30">Building your memory map…</p>
              </div>
              <div
                className={`h-full w-full transition-opacity duration-500 ${graphReady ? 'opacity-100' : 'opacity-0'}`}
              >
                {mountPreview && showFinalGraph && (
                  <BrainGraph
                    // Mount the canvas ONLY once the data is ready to show, and feed
                    // it the final graph directly. Mounting an empty canvas earlier
                    // (to pre-warm it during the fetch) meant a live WebGL context
                    // existed all through the loader phase — and under a flaky GPU
                    // its creation can throw, whose failure path would crossfade the
                    // loader away over a black, still-recovering canvas. No canvas
                    // before there's real content to lay out = no such blackout, and
                    // the sim still lays the final set out (and flies it in) once.
                    graph={previewGraph}
                    centerNodeId={centerNodeId}
                    interactive={false}
                    labelMode="declutter"
                    // Route-gated mount (mountPreview) owns tear-down for GPU, so
                    // pauseWhenHidden's size heuristic stays off — it was what tore
                    // the canvas down mid-load on the transient 0×0 during layout.
                    pauseWhenHidden={false}
                    frameLoop="demand"
                    // Reveal only once a real content frame has painted (not on
                    // canvas creation) — see the graphReady comment above.
                    onPresentable={() => setPresentable(true)}
                    // Fires on a WebGL context loss (independent of pauseWhenHidden):
                    // drop back to the loader while useWebglRecovery remounts the
                    // canvas, then onPresentable re-reveals once it repaints content.
                    onVisibleChange={(v) => {
                      if (!v) setPresentable(false)
                    }}
                  />
                )}
              </div>
              {/* Expand to the full-screen, interactive (orbit/pan/zoom) brain
                  map. Sits above the non-interactive card canvas. */}
              <button
                onClick={() => navigate('/knowledge-graph')}
                className="btn-ghost absolute right-3 top-3 z-10 p-2"
                title="Open the full-screen brain map"
                aria-label="Open the full-screen brain map"
              >
                <Maximize2 className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {composing && (
          <div className="mx-auto mb-5 max-w-4xl">
            <div className="surface-card animate-fade-in p-4">
              <textarea
                autoFocus
                value={draft}
                onChange={(e) => ownDraft() && setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                    e.preventDefault()
                    void save()
                  } else if (e.key === 'Escape') {
                    closeCompose()
                  }
                }}
                rows={3}
                placeholder="Something Omi should remember about you…"
                className="input-field resize-none"
              />
              <div className="mt-3 flex items-center justify-end gap-2">
                <span className="mr-auto text-xs text-white/35">⌘/Ctrl + Enter to save</span>
                <button onClick={closeCompose} className="btn-ghost px-3 py-2" disabled={saving}>
                  Cancel
                </button>
                <button
                  onClick={save}
                  disabled={saving || !draft.trim()}
                  className="btn-primary px-4 py-2 disabled:opacity-40"
                >
                  {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Save'}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Empty (no memories at all) */}
        {!loading && !error && memories.length === 0 && !composing && (
          <EmptyState
            icon={Brain}
            title="No memories yet"
            description="Memories are distilled insights from your conversations. They will show up here as Omi learns about you."
          />
        )}

        {/* No results (filtered empty, default mode) */}
        {!manage && !loading && memories.length > 0 && filtered.length === 0 && (
          <div className="flex flex-col items-center justify-center pt-12 text-center text-white/55">
            <Search className="mb-3 h-9 w-9 opacity-40" />
            <p className="text-sm">No results</p>
            <p className="mt-1 text-xs text-white/40">Try a different search or filter.</p>
            {hasActiveFilters && (
              <button onClick={clearFilters} className="btn-ghost mt-4 px-3 py-1.5 text-sm">
                Clear filters
              </button>
            )}
          </div>
        )}

        {/* Default-mode card grid */}
        {!manage && (
          <ul className="mx-auto grid max-w-4xl grid-cols-1 gap-3 lg:grid-cols-2">
            {rendered.map((m) => (
              <MemoryCard
                key={m.id}
                memory={m}
                onOpen={openDetail}
              />
            ))}
          </ul>
        )}
        {!manage && filtered.length > RENDER_CAP && (
          <p className="mx-auto mt-4 max-w-4xl text-center text-sm text-text-tertiary">
            Showing first {RENDER_CAP} of {filtered.length}.
          </p>
        )}

        {/* Manage-mode selectable list */}
        {manage && (
          <ul className="mx-auto grid max-w-4xl grid-cols-1 gap-3 lg:grid-cols-2">
            {manageRendered.map((m) => {
              const isSel = selected.has(m.id)
              return (
                <li
                  key={m.id}
                  onClick={() => !deleting && toggleSel(m)}
                  className={`surface-card-interactive group cursor-pointer p-5 ${
                    isSel ? 'ring-2 ring-white/40' : ''
                  }`}
                >
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      checked={isSel}
                      disabled={deleting}
                      onChange={() => toggleSel(m)}
                      onClick={(e) => e.stopPropagation()}
                      className="mt-1.5 h-4 w-4 shrink-0"
                    />
                    <div className="min-w-0 flex-1">
                      <p className="line-clamp-3 text-sm leading-relaxed text-text-primary">
                        {m.content}
                      </p>
                      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-text-quaternary">
                        <time>{new Date(m.created_at).toLocaleString()}</time>
                        {m.category && (
                          <span className="badge text-text-tertiary">{m.category}</span>
                        )}
                      </div>
                    </div>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        {manage && manageFiltered.length > RENDER_CAP && (
          <p className="mx-auto mt-4 max-w-4xl text-center text-sm text-text-tertiary">
            Showing first {RENDER_CAP} of {manageFiltered.length}. Selection and delete still apply
            to all {mq ? 'matching' : ''} {manageFiltered.length}.
          </p>
        )}
      </div>

      {/* Detail sheet */}
      {detail && (
        <MemoryDetailSheet
          key={detail.memory.id}
          memory={detail.memory}
          onClose={() => setDetail(null)}
          onEdit={(id, content) => onEdit(id, content, detail.sameOwner)}
          onToggleVisibility={(m) => onToggleVisibility(m, detail.sameOwner)}
          onDelete={(m) => requestDelete(m, detail.sameOwner)}
          onOpenConversation={(id) => {
            setDetail(null)
            navigate(`/conversations/${id}`, { state: { userOpen: id } })
          }}
          togglingVisibility={togglingVis}
        />
      )}

      {/* Undo-delete countdown */}
      {pendingDelete && (
        <UndoDeleteToast
          key={pendingDelete.memory.id}
          onUndo={undoDelete}
          onCommit={() => void commitDelete(pendingDelete.memory, pendingDelete.sameOwner)}
        />
      )}
    </div>
  )
}
