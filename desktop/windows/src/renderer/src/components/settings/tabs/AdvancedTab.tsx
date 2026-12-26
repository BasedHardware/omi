import { useEffect, useState } from 'react'
import { Download, Upload, Wrench, FolderSearch, Network, RotateCcw } from 'lucide-react'
import { auth } from '../../../lib/firebase'
import { toast } from '../../../lib/toast'
import { type MemorySource } from '../../../lib/memoryExtract'
import {
  extractPasteMemories,
  importPasteMemories,
  toastForExtractResult
} from '../../../lib/pasteImport'
import { toastImportTally } from '../../../lib/importToast'
import { buildLocalGraph } from '../../../lib/kgSynthesis'
import {
  summarizeMemories,
  stillAppIndexIds,
  type MemoryBreakdown
} from '../../../lib/memoryCleanup'
import { fetchAllMemories } from '../../../lib/memoriesBulk'
import { runMemoryExport } from '../../../lib/memoryExport'
import { useMemories } from '../../../hooks/useMemories'
import { resetOnboarding } from '../../../lib/preferences'
import { SettingRow } from '../SettingRow'
import { IntegrationsTab } from './IntegrationsTab'
import { DeveloperKeysSection } from './DeveloperKeysSection'
import { AiProfileCard } from './AiProfileCard'
import type { ExportMemory, FileIndexStatus, LocalKGStatus } from '../../../../../shared/types'

export function AdvancedTab(): React.JSX.Element {
  const { memories, refresh } = useMemories()

  // --- File indexing ---
  const [fileIndex, setFileIndex] = useState<FileIndexStatus | null>(null)
  const [scanning, setScanning] = useState(false)
  useEffect(() => {
    window.omi
      .indexFilesStatus()
      .then(setFileIndex)
      .catch(() => setFileIndex(null))
  }, [])
  const rescan = async (): Promise<void> => {
    if (scanning) return
    setScanning(true)
    try {
      setFileIndex(await window.omi.indexFilesScan())
      toast('File index updated', { tone: 'success' })
      void buildLocalGraph().catch(() => {})
    } catch (e) {
      toast('File indexing failed', { tone: 'error', body: (e as Error).message })
    } finally {
      setScanning(false)
    }
  }

  // --- Knowledge graph ---
  const [kgStatus, setKgStatus] = useState<LocalKGStatus | null>(null)
  const [rebuildingKg, setRebuildingKg] = useState(false)
  useEffect(() => {
    window.omi
      .kgStatus()
      .then(setKgStatus)
      .catch(() => setKgStatus(null))
  }, [])
  const rebuildKg = async (): Promise<void> => {
    if (rebuildingKg) return
    setRebuildingKg(true)
    try {
      setKgStatus(await buildLocalGraph())
      toast('Knowledge graph rebuilt', { tone: 'success' })
    } catch (e) {
      toast('Knowledge graph rebuild failed', { tone: 'error', body: (e as Error).message })
    } finally {
      setRebuildingKg(false)
    }
  }

  // --- Import memories ---
  const [dump, setDump] = useState('')
  const [source, setSource] = useState<MemorySource>('chatgpt')
  const [parsed, setParsed] = useState<string[] | null>(null)
  const [profile, setProfile] = useState('')
  const [extracting, setExtracting] = useState(false)
  const [importing, setImporting] = useState(false)

  const extractDump = async (): Promise<void> => {
    if (extracting) return
    setExtracting(true)
    setProfile('')
    try {
      const r = await extractPasteMemories(
        dump,
        source,
        memories.map((m) => m.content)
      )
      setParsed(r.memories)
      setProfile(r.profile)
      toastForExtractResult(r)
    } catch (e) {
      toast('Could not extract memories', { tone: 'error', body: (e as Error).message })
    } finally {
      setExtracting(false)
    }
  }

  const importMemories = async (): Promise<void> => {
    if (!parsed || parsed.length === 0 || importing) return
    setImporting(true)
    const tally = await importPasteMemories(parsed)
    setImporting(false)
    toastImportTally(tally)
    if (tally.ok > 0) await refresh()
    if (!tally.failed) {
      setDump('')
      setParsed(null)
      setProfile('')
    }
  }

  // --- Export memories ---
  const [notionToken, setNotionToken] = useState('')
  const [notionPage, setNotionPage] = useState('')
  const [exporting, setExporting] = useState(false)
  const toExportMemories = (): ExportMemory[] =>
    memories.map((m) => ({
      content: m.content,
      category: m.category ?? null,
      createdAt: m.created_at
    }))

  const runExport = async (target: 'obsidian' | 'file' | 'notion'): Promise<void> => {
    if (exporting) return
    if (memories.length === 0) {
      toast('No memories to export yet', { tone: 'warn' })
      return
    }
    if (target === 'notion' && (!notionToken.trim() || !notionPage.trim())) {
      toast('Enter your Notion token and parent page ID', { tone: 'warn' })
      return
    }
    setExporting(true)
    try {
      const r = await runMemoryExport(
        target,
        toExportMemories(),
        target === 'notion'
          ? { token: notionToken.trim(), parentPageId: notionPage.trim() }
          : undefined
      )
      if (!r.canceled) {
        toast(`Exported ${r.count} memor${r.count === 1 ? 'y' : 'ies'}`, {
          tone: 'success',
          body: r.location
        })
      }
    } catch (e) {
      toast('Export failed', { tone: 'error', body: (e as Error).message })
    } finally {
      setExporting(false)
    }
  }

  // --- Memory maintenance ---
  const [memBreakdown, setMemBreakdown] = useState<MemoryBreakdown | null>(null)
  const [memAuditing, setMemAuditing] = useState(false)
  const [memDeleting, setMemDeleting] = useState(false)
  const [memDeleteProgress, setMemDeleteProgress] = useState<string | null>(null)

  const auditMemories = async (): Promise<void> => {
    if (memAuditing || memDeleting) return
    setMemAuditing(true)
    try {
      setMemBreakdown(summarizeMemories(await fetchAllMemories()))
    } catch (e) {
      toast('Could not load memories', { tone: 'error', body: (e as Error).message })
    } finally {
      setMemAuditing(false)
    }
  }

  const deleteAppIndexMemories = async (): Promise<void> => {
    const shown = memBreakdown?.appIndex ?? []
    if (shown.length === 0 || memDeleting) return
    if (
      !window.confirm(
        `Permanently delete the ${shown.length} app/file memories in the list? This cannot be undone.`
      )
    )
      return
    setMemDeleting(true)
    setMemDeleteProgress(null)

    // A note may have been changed on another device since Analyze, so look again and
    // delete only what is still the note the person saw.
    let ids: string[]
    let token: string | undefined
    try {
      ids = stillAppIndexIds(shown, await fetchAllMemories())
      token = await auth.currentUser?.getIdToken(true)
    } catch (e) {
      toast('Nothing was deleted', { tone: 'error', body: (e as Error).message })
      setMemDeleting(false)
      return
    }
    if (!token) {
      toast('Sign in required to delete memories', { tone: 'warn' })
      setMemDeleting(false)
      return
    }
    const changed = shown.length - ids.length
    if (ids.length === 0) {
      toast('Nothing was deleted', { body: 'These memories changed since you analyzed them.' })
      setMemDeleting(false)
      await auditMemories()
      return
    }

    // Main-process bulk delete via DELETE /v3/memories/batch: one gate hold per
    // 100-id chunk instead of N single deletes colliding on the account-wide
    // destructive-operation gate (409) and the 60/hour single-delete limiter.
    const offProgress = window.omi.onMemoriesDeleteProgress((p) =>
      setMemDeleteProgress(`${p.deleted}/${ids.length}`)
    )
    try {
      const result = await window.omi.memoriesBulkDelete({ token, ids })
      toast(`Deleted ${result.deleted} of ${ids.length} memories`, {
        tone: result.failed ? 'warn' : 'success',
        body: result.failed
          ? `${result.failed} failed${result.firstError ? ` — ${result.firstError}` : ''}. Analyze again to retry.`
          : changed
            ? `${changed} changed since you analyzed them and stayed.`
            : undefined
      })
    } catch (e) {
      toast('Delete failed', { tone: 'error', body: (e as Error).message })
    } finally {
      offProgress()
      setMemDeleting(false)
    }
    await refresh()
    await auditMemories()
  }

  const replayOnboarding = (): void => {
    resetOnboarding()
    window.location.reload()
  }

  return (
    <>
      <SettingRow
        icon={Download}
        title="Import memories"
        subtitle="Paste a ChatGPT/Claude “everything you remember about me” reply; Omi extracts distinct, durable facts."
        keywords="import chatgpt claude memories paste extract"
      >
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <span className="text-sm text-text-tertiary">Exported from</span>
            {(['chatgpt', 'claude'] as const).map((s) => (
              <button
                key={s}
                onClick={() => setSource(s)}
                className={`rounded-md px-3 py-1 text-sm ${source === s ? 'btn-primary' : 'btn-ghost'}`}
              >
                {s === 'chatgpt' ? 'ChatGPT' : 'Claude'}
              </button>
            ))}
          </div>
          <textarea
            value={dump}
            onChange={(e) => {
              setDump(e.target.value)
              setParsed(null)
              setProfile('')
            }}
            rows={5}
            placeholder="Paste the assistant’s full reply here…"
            className="input-field resize-none"
          />
          <div className="flex items-center gap-2">
            <button
              onClick={extractDump}
              disabled={!dump.trim() || extracting || importing}
              className="btn-ghost disabled:opacity-40"
            >
              {extracting ? 'Extracting…' : 'Extract memories'}
            </button>
            {parsed && parsed.length > 0 && (
              <button
                onClick={importMemories}
                disabled={importing}
                className="btn-primary px-4 py-2 disabled:opacity-40"
              >
                {importing
                  ? 'Importing…'
                  : `Import ${parsed.length} memor${parsed.length === 1 ? 'y' : 'ies'}`}
              </button>
            )}
          </div>
          {profile && (
            <p className="glass-subtle rounded-lg px-4 py-3 text-sm italic text-text-tertiary">
              {profile}
            </p>
          )}
          {parsed && parsed.length > 0 && (
            <ul className="glass-subtle max-h-40 overflow-y-auto rounded-lg px-4 py-3 text-sm text-text-tertiary">
              {parsed.map((m, i) => (
                <li key={i} className="py-0.5">
                  • {m}
                </li>
              ))}
            </ul>
          )}
        </div>
      </SettingRow>

      <SettingRow
        icon={Upload}
        title="Export memories"
        subtitle={`Export your ${memories.length} memor${memories.length === 1 ? 'y' : 'ies'} as Markdown (Obsidian, a plain file, or Notion).`}
        keywords="export obsidian notion file markdown"
      >
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => runExport('obsidian')}
              disabled={exporting}
              className="btn-ghost disabled:opacity-40"
            >
              Obsidian vault…
            </button>
            <button
              onClick={() => runExport('file')}
              disabled={exporting}
              className="btn-ghost disabled:opacity-40"
            >
              Plain file…
            </button>
          </div>
          <div className="border-t border-white/5 pt-3">
            <p className="mb-2 text-sm text-text-tertiary">
              Notion — paste an internal-integration token and a page ID it can access.
            </p>
            <input
              value={notionToken}
              onChange={(e) => setNotionToken(e.target.value)}
              placeholder="Notion integration token (secret_…)"
              className="glass-subtle mb-2 w-full rounded-lg px-4 py-3 text-sm text-text-secondary focus:outline-none"
            />
            <input
              value={notionPage}
              onChange={(e) => setNotionPage(e.target.value)}
              placeholder="Parent page ID"
              className="glass-subtle mb-2 w-full rounded-lg px-4 py-3 text-sm text-text-secondary focus:outline-none"
            />
            <button
              onClick={() => runExport('notion')}
              disabled={exporting}
              className="btn-ghost disabled:opacity-40"
            >
              {exporting ? 'Exporting…' : 'Export to Notion'}
            </button>
          </div>
        </div>
      </SettingRow>

      <SettingRow
        icon={Wrench}
        title="Memory maintenance"
        subtitle="Find and remove notes that old versions made from your apps and files. Only the listed notes are deleted, everything else stays. Analyze is read-only."
        keywords="maintenance cleanup delete app file index memories audit"
      >
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <button
              onClick={auditMemories}
              disabled={memAuditing || memDeleting}
              className="btn-ghost disabled:opacity-40"
            >
              {memAuditing ? 'Analyzing…' : 'Analyze memories'}
            </button>
            {memBreakdown && memBreakdown.appIndex.length > 0 && (
              <button
                onClick={deleteAppIndexMemories}
                disabled={memDeleting || memAuditing}
                className="btn-primary px-4 py-2 disabled:opacity-40"
              >
                {memDeleting
                  ? `Deleting ${memDeleteProgress ?? ''}…`
                  : `Delete ${memBreakdown.appIndex.length} app/file memories`}
              </button>
            )}
          </div>
          {memBreakdown && (
            <div className="glass-subtle rounded-lg px-4 py-3 text-sm text-text-tertiary">
              <p className="mb-2 text-text-secondary">
                {memBreakdown.total} total memories ·{' '}
                <span className="text-text-primary">{memBreakdown.appIndex.length}</span> app/file
                notes to delete
              </p>
              {memBreakdown.appIndex.length > 0 && (
                <ul className="mb-3 max-h-32 overflow-y-auto">
                  {memBreakdown.appIndex.map((m) => (
                    <li key={m.id} className="py-0.5">
                      • {m.content}
                    </li>
                  ))}
                </ul>
              )}
              <p className="mb-1 text-text-secondary">{memBreakdown.keptCount} stay, by tag:</p>
              <ul className="max-h-40 overflow-y-auto">
                {memBreakdown.keptGroups.map((g) => (
                  <li key={g.key} className="py-0.5">
                    <span className="text-text-primary">{g.count}</span> — {g.key}
                    {g.samples[0] ? (
                      <span className="opacity-60"> · e.g. “{g.samples[0]}”</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </SettingRow>

      {/* Integrations (Sticky Notes, Google) live under Advanced. */}
      <IntegrationsTab />

      {/* AI profile — Mac renders this as the aiUserProfileSubsection in Advanced. */}
      <AiProfileCard />

      {/* Developer API Keys (BYOK) — Mac renders this as an Advanced subsection. */}
      <DeveloperKeysSection />

      <SettingRow
        icon={FolderSearch}
        title="File indexing"
        subtitle={
          fileIndex
            ? `${fileIndex.filesIndexed.toLocaleString()} items indexed${
                fileIndex.lastRunAt
                  ? ` · last run ${new Date(fileIndex.lastRunAt).toLocaleString()}`
                  : ''
              }`
            : 'Indexes file names/metadata locally (contents never read or uploaded).'
        }
        keywords="file index scan rescan local"
        control={
          <button onClick={rescan} disabled={scanning} className="btn-ghost disabled:opacity-40">
            {scanning ? 'Indexing…' : 'Re-scan now'}
          </button>
        }
      />

      <SettingRow
        icon={Network}
        title="Knowledge graph"
        subtitle={
          kgStatus
            ? `${kgStatus.nodeCount.toLocaleString()} nodes · ${kgStatus.edgeCount.toLocaleString()} relationships${
                kgStatus.lastBuiltAt
                  ? ` · last built ${new Date(kgStatus.lastBuiltAt).toLocaleString()}`
                  : ''
              }`
            : 'A local graph of your projects, tech, people, and apps — used to ground chat answers.'
        }
        keywords="knowledge graph rebuild kg nodes"
        control={
          <button
            onClick={rebuildKg}
            disabled={rebuildingKg}
            className="btn-ghost disabled:opacity-40"
          >
            {rebuildingKg ? 'Rebuilding…' : 'Rebuild now'}
          </button>
        }
      />

      <SettingRow
        icon={RotateCcw}
        title="Replay onboarding"
        subtitle="Run the startup wizard again from the beginning."
        keywords="onboarding wizard replay reset"
        control={
          <button onClick={replayOnboarding} className="btn-ghost">
            Replay
          </button>
        }
      />
    </>
  )
}
