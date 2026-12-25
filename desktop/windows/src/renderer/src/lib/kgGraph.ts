import { nodeId, slugify } from './kgTech'
import type {
  LocalKGEdge,
  LocalKGNode,
  LocalKGNodeType,
  LocalKnowledgeGraph
} from '../../../shared/types'

// Intermediate shapes: the LLM emits nodes typed by `type` and edges that
// reference nodes by label. mergeGraph turns these into id-keyed LocalKG*.
export type ParsedNode = {
  label: string
  nodeType: LocalKGNodeType
  summary: string
  aliases?: string[]
  sourceRefs?: string[]
}
export type ParsedEdge = { sourceLabel: string; targetLabel: string; label: string }
export type ParsedGraph = { nodes: ParsedNode[]; edges: ParsedEdge[] }

// Combine deterministic nodes (technology/app) with LLM-synthesized nodes
// (deterministic wins on id collision), then resolve LLM edges from labels to
// node ids, dropping dangling and self-edges.
export function mergeGraph(
  deterministic: LocalKGNode[],
  parsed: ParsedGraph,
  now: number
): LocalKnowledgeGraph {
  const byId = new Map<string, LocalKGNode>()
  for (const n of deterministic) byId.set(n.id, n)
  for (const pn of parsed.nodes) {
    const id = nodeId(pn.label, pn.nodeType)
    if (byId.has(id)) continue
    byId.set(id, {
      id,
      label: pn.label,
      nodeType: pn.nodeType,
      summary: pn.summary,
      source: 'memories',
      createdAt: now,
      ...(pn.aliases ? { aliases: pn.aliases } : {}),
      ...(pn.sourceRefs ? { sourceRefs: pn.sourceRefs } : {})
    })
  }

  // Edges reference nodes by label, so resolve label -> id. Keyed by lowercase
  // label only; if two nodes share a label across types, last-writer-wins. The
  // LLM emits no type on edge endpoints, so a richer key would not help here.
  const labelToId = new Map<string, string>()
  for (const n of byId.values()) labelToId.set(n.label.toLowerCase(), n.id)

  const edges: LocalKGEdge[] = []
  const seen = new Set<string>()
  for (const pe of parsed.edges) {
    const sourceId = labelToId.get(pe.sourceLabel.toLowerCase())
    const targetId = labelToId.get(pe.targetLabel.toLowerCase())
    if (!sourceId || !targetId || sourceId === targetId) continue
    const id = `${sourceId}->${targetId}:${slugify(pe.label)}`
    if (seen.has(id)) continue
    seen.add(id)
    edges.push({ id, sourceId, targetId, label: pe.label, createdAt: now })
  }
  return { nodes: [...byId.values()], edges }
}
