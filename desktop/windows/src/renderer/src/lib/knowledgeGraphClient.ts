import type { AxiosRequestConfig } from 'axios'
import { omiApi } from './apiClient'
import { mapGraphResponse, mapRebuildResponse } from './knowledgeGraphMap'
import type { KnowledgeGraph, RebuildResult } from '../../../shared/types'
import type { KnowledgeGraphResponse } from './omiApi.generated'

type SessionRequest = AxiosRequestConfig & { __canSend: () => boolean }

// `canSend` is asked again after every wait and before every retry.
export async function fetchKnowledgeGraph(canSend: () => boolean): Promise<KnowledgeGraph> {
  const options: SessionRequest = { __canSend: canSend }
  const r = await omiApi.get<KnowledgeGraphResponse>('/v1/knowledge-graph', options)
  return mapGraphResponse(r.data)
}

// Server-side background rebuild from up to 500 memories. Rate-limited.
export async function rebuildKnowledgeGraph(canSend: () => boolean): Promise<RebuildResult> {
  const options: SessionRequest = { __canSend: canSend }
  const r = await omiApi.post('/v1/knowledge-graph/rebuild', undefined, options)
  return mapRebuildResponse(r.data)
}

// Exported for a later milestone (delete-graph UI); intentionally unused in Milestone A.
export async function deleteKnowledgeGraph(): Promise<void> {
  await omiApi.delete('/v1/knowledge-graph')
}
