/**
 * Conversation / memory / message / knowledge-graph types.
 *
 * Schema authority for backend REST DTOs lives in `@/lib/omiApi.generated.ts`,
 * generated from `docs/api-reference/app-client-openapi.json`. This file only
 * re-exports those generated types under the names the rest of the app imports,
 * plus behavior-only adapters (grouping, SSE streaming, client UI state) that
 * are not backend schema.
 *
 * Drift note: the previous hand-written `ServerMessage` used `from_integration`
 * and `plugin_id`. Backend Pydantic (`backend/models/chat.py` `Message`) is
 * authority and exposes `from_external_integration` plus both `app_id` and
 * `plugin_id` (kept in sync by `_sync_app_and_plugin_ids`). Generated `Message`
 * mirrors that authority; consumers should use `from_external_integration` and
 * `app_id` for new code. `MessageChunk`/`MessageChunkType` describe the SSE
 * streaming protocol (out of REST scope) and remain local types.
 */

export type {
  AppResult,
  AudioFile,
  AudioFileUrlInfo,
  ConversationPhoto,
  ConversationScreenFrame,
  ConversationScreenFrameSet,
  ConversationStatus,
  Event,
  Geolocation,
  MemoryCategory,
  NormalizedRect,
  ScreenFrameGround,
  ScreenFrameSharingUpdateRequest,
} from '@/lib/omiApi.generated';

/**
 * Meeting-note screenshot ("screen frame") types. Formerly hand-written in
 * `@/types/screenFrames` (TODO(screen-frames) #12155) as a stopgap while the
 * screen-frame-egress routes were being built concurrently across
 * backend/desktop/web; the OpenAPI spec has since been regenerated with them,
 * so those types are re-exported above like everything else in this file.
 *
 * Two optionality differences from the old hand-written shapes, both now
 * resolved at call sites rather than papered over here:
 * - `ConversationScreenFrameSet.banner`/`.strip` are optional in the
 *   generated schema (the old hand-written type required them); consumers
 *   default an absent `strip` to `[]` and treat an absent `banner` as `null`
 *   (see `@/lib/screenFrames`).
 * - `ConversationScreenFrame.ground` is now *required* (the old hand-written
 *   type marked it optional for pre-`ground` records); `ScreenFrameGround.stops`
 *   is a general `string[]` rather than a 2-tuple, so
 *   `ConversationScreenFrameBanner` still defaults each stop defensively.
 *
 * `ScreenFrameSourceBadge` (the presentational label/icon union) has no
 * generated equivalent — it's UI-only, not backend schema — so it stays local
 * to `ConversationScreenFrameBanner`, derived from the generated
 * `source_badge` field rather than re-declared.
 */

// `Memory` and `TranscriptSegment` aliases are defined below as intersections
// because consumers read client-enriched fields the backend REST schema does
// not expose (MemoryDB is the REST shape; speaker_name is client-computed).
import type { MemoryDB } from '@/lib/omiApi.generated';
/** `owner_only`: the server returns this row to its signed-in owner and to no other reader. */
export type Memory = MemoryDB & { owner_only?: boolean };

import type {
  ActionItemResponse,
  AppResult,
  Conversation as GeneratedConversation,
  Section as GeneratedSection,
  Structured as GeneratedStructured,
} from '@/lib/omiApi.generated';
import type { ActionItem as GeneratedActionItem } from '@/lib/omiApi.generated';
import type {
  FileChat,
  Message,
  MessageSender,
  MessageType,
  TranscriptSegment as GeneratedTranscriptSegment,
} from '@/lib/omiApi.generated';

/**
 * Legacy alias for the generated `AppResult` schema (backend
 * `AppResult` Pydantic model). Both expose `app_id` + `content`.
 */
export type AppResponse = import('@/lib/omiApi.generated').AppResult;

/**
 * `ActionItem` is the legacy alias for the generated `ActionItemResponse`
 * schema — the backend REST authority for `/v1/action-items`. The structured
 * `ActionItem` model embedded in `Conversation.structured.action_items` is a
 * subset (no `id`), but the tasks UI always reads from the standalone endpoint,
 * so this alias carries the full standalone shape including `id`.
 */
export type ActionItem = ActionItemResponse;

/** Keep the generated structured ActionItem shape reachable for documentation. */
export type StructuredActionItem = GeneratedActionItem;

export type MeetingType =
  | 'interview'
  | 'intro'
  | 'sales'
  | 'customer'
  | 'one_on_one'
  | 'team_sync'
  | 'planning'
  | 'demo'
  | 'social'
  | 'other';

export interface NoteParticipant {
  name?: string | null;
  email?: string | null;
  organization?: string | null;
  role?: string | null;
  is_ai_agent?: boolean | null;
  source?: 'roster' | 'transcript' | null;
}

export type NoteInsightKind = 'prior_meeting' | 'goal' | 'memory' | 'person';

export interface NoteInsight {
  text?: string | null;
  kind?: NoteInsightKind | null;
}

export type ConversationSection = GeneratedSection & {
  kind?: 'main' | 'side_notes' | null;
};

export type Structured = Omit<GeneratedStructured, 'sections'> & {
  sections?: ConversationSection[];
  participants?: NoteParticipant[] | null;
  meeting_type?: MeetingType | null;
  insights?: NoteInsight[] | null;
};

export type Conversation = Omit<GeneratedConversation, 'structured'> & {
  structured: Structured;
  /** Optional server Home projection, independent of pipeline status. */
  home_step?: string | null;
  /** Set when the audio has no transcript yet and a summary retry would be refused. */
  transcription_wait?: 'overdue' | 'failed' | null;
};

/**
 * Transcript segment as consumed by the renderer. The generated
 * `TranscriptSegment` is the backend REST authority; `speaker_name` is a
 * client-computed display field (resolved from people/speaker_id) that the
 * backend model does not expose.
 */
export type TranscriptSegment = GeneratedTranscriptSegment & {
  speaker_name?: string;
};

/**
 * Memory visibility. The backend `Memory.visibility` Pydantic field is typed
 * as `str` (default `'private'`), so it does not surface as an enum in the
 * generated schema. This union is the client-side constraint used by the UI
 * toggle and matches the values the backend accepts.
 */
export type MemoryVisibility = 'public' | 'private';

/**
 * Grouped action items by time period. Client-side view model over the
 * generated `ActionItem` schema.
 */
export interface GroupedActionItems {
  overdue: ActionItem[];
  today: ActionItem[];
  tomorrow: ActionItem[];
  thisWeek: ActionItem[];
  later: ActionItem[];
  noDueDate: ActionItem[];
  completed: ActionItem[];
}

/**
 * Paginated search response. The backend `/v1/conversations/search` route
 * returns raw Typesense docs as loose maps, so the generated
 * `SearchConversationsResponse` types `items` as `Array<Record<string, unknown>>`.
 * This adapter re-types items as `Conversation[]` for app consumers; the field
 * set is the same `Conversation` schema authority.
 */
export interface ConversationSearchResponse {
  items: GeneratedConversation[];
  current_page: number;
  total_pages: number;
}

/**
 * Grouped conversations by date. Client-side view model.
 */
export interface GroupedConversations {
  [dateKey: string]: GeneratedConversation[];
}

// =============================================================================
// Knowledge Graph Types
// =============================================================================
// The backend `/v1/knowledge-graph` route returns `KnowledgeGraphResponse`
// with `nodes`/`edges` typed as `Array<Record<string, unknown>>` (loose maps).
// Until the backend exposes typed node/edge schemas, these local types describe
// the shape the app renders. They are NOT backend schema authority.

export type KnowledgeGraphNodeType =
  | 'person'
  | 'place'
  | 'organization'
  | 'thing'
  | 'concept';

export interface KnowledgeGraphNode {
  id: string;
  label: string;
  node_type: KnowledgeGraphNodeType;
  aliases: string[];
  memory_ids: string[];
}

export interface KnowledgeGraphEdge {
  id: string;
  source_id: string;
  target_id: string;
  label: string;
  memory_ids: string[];
}

export interface KnowledgeGraph {
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
}

// =============================================================================
// Chat / Message Types
// =============================================================================

export type { MessageSender, MessageType } from '@/lib/omiApi.generated';

/**
 * `MessageFile` is the legacy alias for the generated `FileChat` schema
 * (backend `FileChat` Pydantic model). `thumbnail_name` -> `thumb_name` is the
 * only rename; both map to the same backend field.
 */
export type MessageFile = FileChat;

/**
 * `MessageMemory` matches the generated `MessageConversation` schema exactly.
 */
export type { MessageConversation as MessageMemory } from '@/lib/omiApi.generated';

/**
 * `ServerMessage` is the legacy alias for the generated `Message` schema —
 * the backend REST authority for chat messages. Use `Message` in new code.
 */
export type ServerMessage = Message;

/**
 * Streaming SSE chunk shape (NOT a REST DTO). The `/v2/messages` streaming
 * protocol emits these chunks; out of scope for OpenAPI REST SSoT.
 */
export type MessageChunkType = 'think' | 'data' | 'done' | 'message' | 'error';

export interface MessageChunk {
  type: MessageChunkType;
  text: string;
  message?: ServerMessage;
}

/**
 * Optimistic client-side message state for the chat UI. Distinct from
 * `ServerMessage`/`Message` because it carries UI-only fields
 * (`ask_for_nps`) that the backend REST schema does not expose.
 */
export interface ClientMessage extends ServerMessage {
  ask_for_nps?: boolean;
}

/**
 * Request body for `POST /v2/messages`. Matches generated `SendMessageRequest`.
 */
export type { SendMessageRequest } from '@/lib/omiApi.generated';
