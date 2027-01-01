---
title: "Chat System Architecture"
icon: "comments"
description: "A comprehensive technical deep dive into how Omi's intelligent chat system processes questions, routes them through LangGraph, calls tools, and generates contextual responses."
---

## Overview

Omi's chat system is a sophisticated **agentic AI pipeline** that enables users to have intelligent conversations about their recorded memories, calendar events, health data, and more. This document provides a complete technical understanding of how questions flow through the system.

<CardGroup cols={3}>
  <Card title="Classifies" icon="filter">
    Determines if context is needed
  </Card>
  <Card title="Routes" icon="route">
    Simple, Agentic, or Persona path
  </Card>
  <Card title="Tools" icon="wrench">
    22+ integrated data sources
  </Card>
  <Card title="Retrieves" icon="magnifying-glass">
    Vector search & metadata filters
  </Card>
  <Card title="Cites" icon="link">
    Links to source conversations
  </Card>
  <Card title="Streams" icon="tower-broadcast">
    Real-time thinking & response
  </Card>
</CardGroup>

## System Architecture Diagram

```mermaid
flowchart TD
    subgraph Client["📱 Flutter App"]
        Q[User Question]
    end

    subgraph Backend["🖥️ FastAPI Backend"]
        Router{LangGraph<br/>Router}
    end

    Q --> Router

    Router -->|Simple| NC[No Context Path]
    Router -->|Context Needed| A[Agentic Path]
    Router -->|Persona App| P[Persona Path]

    NC --> LLM1[Direct LLM<br/>Response]
    A --> Tools[Tool Calls<br/>registered tools]
    Tools --> LLM2[LLM with<br/>Context]
    P --> LLM3[Persona LLM<br/>Response]

    LLM1 --> Stream[Streaming Response]
    LLM2 --> Stream
    LLM3 --> Stream

    Stream --> |with citations| Q
```

## Desktop message persistence

`POST /v2/desktop/messages` persists completed desktop chat messages; it does not generate or stream replies. For a new message, `database/chat.py::save_message` commits the message and the existing session's `message_count`, `preview` (first 100 characters), and `updated_at` together in one Firestore transaction. A missing session is not recreated. Explicit transaction contention is retried with a bounded budget and fresh transactions; unrelated or ambiguous provider errors remain errors.

Clients should keep the same `client_message_id` when retrying. A matching replay returns the stored message without incrementing the session again; changed payloads conflict, while higher journal revisions retain their existing enrichment behavior. Without a client ID, a retry after a lost acknowledgment can still create a second message. This boundary prevents new partial saves; it does not repair historical session counts or make session acquisition and quota recording part of the message transaction.

## The Three Routing Paths

<Tabs>
  <Tab title="No Context" icon="comment">
    ### Path 1: No Context Conversation

    **When triggered:** Simple greetings, general advice, brainstorming questions

    **Classification criteria** (from `requires_context()` function):
    - Greetings: "Hi", "Hello", "How are you?"
    - General knowledge: "What's the capital of France?"
    - Advice without personal context: "Tips for productivity"

    **Processing:**
    ```python
    # Location: backend/utils/retrieval/graph.py
    def no_context_conversation(state: ChatState, config: RunnableConfig):
        # Direct LLM call without tool access
        # Fast response, no memory retrieval
    ```

    <Tip>
    This path provides the fastest responses since no external data retrieval is needed.
    </Tip>
  </Tab>
  <Tab title="Agentic" icon="robot">
    ### Path 2: Agentic Context-Dependent Conversation

    **When triggered:** Questions requiring personal data, temporal queries, integration lookups

    **Classification criteria:**
    - References to "my", "I", personal data
    - Temporal references: "yesterday", "last week", "this morning"
    - Questions about conversations, memories, calendar, health
    - Requests involving connected services

    **Processing:**
    ```python
    # Location: backend/utils/retrieval/agentic.py
    # LangGraph ReAct agent with full tool access
    # LLM autonomously decides which tools to call
    # Can make multiple tool calls to gather comprehensive context
    ```

    <Info>
    This is the most powerful path - the LLM can call the registered platform tools to gather comprehensive context before answering.
    </Info>
  </Tab>
  <Tab title="Persona" icon="mask">
    ### Path 3: Persona Question

    **When triggered:** Questions directed at persona-based apps (e.g., "Ask Einstein")

    **Processing:**
    - Uses the app's configured `persona_prompt`
    - Character-consistent responses
    - May have limited tool access based on app configuration

    <Note>
    Persona apps can customize which tools are available, allowing for focused conversational experiences.
    </Note>
  </Tab>
</Tabs>

## Classification Logic

The `requires_context()` function determines the routing path:

```python
# Location: backend/utils/retrieval/graph.py
def requires_context(messages: list) -> bool:
    """
    Uses GPT-4-mini for fast classification.

    Returns True if question needs:
    - Personal memories/conversations
    - Calendar/email/health data
    - Temporal context
    - User-specific information
    """
```

## The Agentic Tool System

### How Tool Calling Works

The LangGraph ReAct agent follows this cycle:

<Steps>
  <Step title="Receive Question" icon="inbox">
    System prompt provides tool descriptions, user's timezone, and citation instructions
  </Step>
  <Step title="Decide Tools" icon="brain">
    LLM autonomously decides which tool(s) to call based on question intent
  </Step>
  <Step title="Execute Tools" icon="play">
    Tool calls are executed and results returned to the agent
  </Step>
  <Step title="Synthesize or Continue" icon="arrows-rotate">
    Agent synthesizes response OR makes additional tool calls if more context needed
  </Step>
  <Step title="Generate Answer" icon="message">
    Final answer generated with proper `[1][2]` citations linking to source conversations
  </Step>
</Steps>

### Available Tools (22+)

<Info>
Tools are loaded dynamically based on user's enabled integrations and installed apps.
</Info>

<AccordionGroup>
  <Accordion title="Conversation & Memory Tools" icon="comments">
    Core tools for retrieving user's conversations and extracted memories.

    | Tool | Purpose | Key Parameters |
    |------|---------|----------------|
    | `get_conversations_tool` | Retrieve by date range | `start_date`, `end_date`, `limit`, `include_transcript` |
    | `search_conversations_tool` | Semantic search | `query`, `start_date`, `end_date`, `limit` |
    | `get_memories_tool` | Personal facts about user | `limit`, `offset` |
  </Accordion>

  <Accordion title="Action Item Tools" icon="check-circle">
    Manage tasks and to-dos extracted from conversations.

    | Tool | Purpose |
    |------|---------|
    | `get_action_items_tool` | Retrieve pending tasks |
    | `create_action_item_tool` | Create new task |
    | `update_action_item_tool` | Mark complete/update |
  </Accordion>

  <Accordion title="Calendar Tools (Google Calendar)" icon="calendar">
    Full CRUD operations on user's Google Calendar.

    | Tool | Purpose |
    |------|---------|
    | `get_calendar_events_tool` | Fetch events by date/person |
    | `create_calendar_event_tool` | Create meetings with attendees |
    | `update_calendar_event_tool` | Modify existing events |
    | `delete_calendar_event_tool` | Cancel meetings |
  </Accordion>

  <Accordion title="Integration Tools" icon="plug">
    Connect to external services for richer context.

    | Tool | Service | Purpose |
    |------|---------|---------|
    | `get_gmail_messages_tool` | Gmail | Search emails |
    | `get_whoop_sleep_tool` | Whoop | Sleep data |
    | `get_whoop_recovery_tool` | Whoop | Recovery scores |
    | `get_whoop_workout_tool` | Whoop | Workout history |
    | `search_notion_pages_tool` | Notion | Search workspace |
    | `get_twitter_tweets_tool` | Twitter/X | Recent tweets |
    | `get_github_pull_requests_tool` | GitHub | Open PRs |
    | `get_github_issues_tool` | GitHub | Open issues |
    | `perplexity_web_search_tool` | Perplexity | Web search |
  </Accordion>

  <Accordion title="Agent Tool" icon="paper-plane">
    `send_to_agent` passes a request that none of the other tools does to the agent the user connected. See
    [Pendant Lead Agent](#pendant-lead-agent).
  </Accordion>

  <Accordion title="Dynamic App Tools" icon="puzzle-piece">
    Third-party apps can define custom tools that become available when users enable them.

    ```python
    # Location: backend/utils/retrieval/tools/app_tools.py
    def load_app_tools(uid: str) -> List[Callable]:
        """
        Loads tools from user's enabled apps.
        Each app can define chat_tools in its configuration.
        """
    ```

    <Tip>
    See [Chat Tools for Apps](/doc/developer/apps/ChatTools) to learn how to build custom tools.
    </Tip>
  </Accordion>
</AccordionGroup>

### Safety Guards

```python
# Maximum 10 tool calls per question (prevents runaway loops)
# Maximum 500K tokens in context (prevents context overflow)
# 30-second timeout per external API call
```

## Vector Search Deep Dive

```mermaid
sequenceDiagram
    participant Agent as 🤖 LLM Agent
    participant Tool as 🔧 Vector Search Tool
    participant Embed as 📊 OpenAI Embeddings
    participant Pine as 🌲 Pinecone
    participant Fire as 🔥 Firestore

    Agent->>Tool: search_conversations_tool(query, dates)
    Tool->>Embed: embed_query("John project discussion")
    Embed-->>Tool: [0.012, -0.034, 0.056, ...] (3,072 dims)
    Tool->>Pine: query(vector, uid filter, date range)
    Pine-->>Tool: [conv_id_456, conv_id_789] ranked by similarity
    Tool->>Fire: get_conversations_by_id(ids)
    Fire-->>Tool: Full conversation data
    Tool-->>Agent: Formatted context with citations
```

### Configuration

| Setting | Value |
|---------|-------|
| Database | Pinecone (serverless) |
| Embedding Model | `text-embedding-3-large` (OpenAI) |
| Vector Dimensions | 3,072 |
| Namespace | `"ns1"` |
| Vector ID Format | `{uid}-{conversation_id}` |

### What Gets Embedded vs Stored as Metadata

| Data | Embedded? | Metadata? |
|------|-----------|-----------|
| Title | Yes | No |
| Overview/Summary | Yes | No |
| Action Items | Yes | No |
| Full Transcript | No (too large) | No |
| People Mentioned | No | Yes |
| Topics | No | Yes |
| Entities | No | Yes |
| Dates Mentioned | No | Yes |
| `created_at` | No | Yes (Unix timestamp) |

### Vector Creation (Write Path)

```python
# Location: backend/utils/conversations/process_conversation.py
# Triggered after conversation processing completes

def save_structured_vector(uid: str, conversation: Conversation):
    """
    1. Generate embedding from conversation.structured
       (title + overview + action_items + events)
    2. Extract metadata via LLM (people, topics, entities, dates)
    3. Upsert to Pinecone with metadata
    """
```

<Note>
Vectors are created ONCE during initial processing, not on every edit. Reprocessed conversations do NOT create new vectors.
</Note>

### Vector Query (Read Path)

```python
# Location: backend/database/vector_db.py

def query_vectors(query: str, uid: str, starts_at: int, ends_at: int, k: int):
    """
    1. Embed query using text-embedding-3-large
    2. Query Pinecone with uid filter and optional date range
    3. Return top-k conversation IDs ranked by similarity
    """

def query_vectors_by_metadata(uid, vector, dates_filter, people, topics, entities, dates, limit):
    """
    Advanced query with metadata filters.
    Includes fallback: if no results with filters, retries without them.
    """
```

## Memories System

Memories are distinct from Conversations. They are **structured facts** extracted about the user over time.

### Memory Categories

| Category | Examples |
|----------|----------|
| `interesting` | Hobbies, opinions, stories |
| `system` | Preferences, habits |
| `manual` | User-defined facts |

### Extraction Rules

```python
# From backend/utils/llm/chat.py

# Maximum 15 words per memory
# Must pass "shareability test" - worth telling someone
# Max 2 interesting + 2 system memories per conversation
# NO duplicate/near-duplicate facts
# NO mundane details (eating, sleeping, commuting)
```

### Memory Retrieval in Chat

```python
# Tool: get_memories_tool
# Returns formatted list of known facts about user
# Used when questions ask "What do you know about me?"
```

## Chat Sessions & Context

### Session Structure

```python
# Location: backend/database/chat.py

# Chat sessions group related messages
# Each session tracks:
# - message_ids: List of message IDs
# - file_ids: Uploaded files for this session
# - openai_thread_id: For file-based chat
```

### Context Window

```python
# Last 10 messages included in context
# Enables follow-up questions without re-stating context
# Older messages summarized or excluded
```

### Citation System

The LLM generates citations in `[1][2]` format:

```python
# Citation rules:
# - No space before citation: "discussed this[1]" not "discussed this [1]"
# - Citations map to conversation IDs
# - Post-processing extracts citations → memories_id field
# - Frontend displays linked conversation cards
```

## System Prompt Structure

The main system prompt includes:

```python
# Location: backend/utils/llm/chat.py - _get_agentic_qa_prompt()

# 1. Current datetime in user's timezone
# 2. Tool usage instructions
# 3. DateTime formatting rules for tool calls
# 4. Conversation retrieval strategies (5-step strategy)
# 5. Citation format instructions
# 6. Memory extraction guidelines
```

### DateTime Formatting Rules

<Warning>
Critical for correct tool behavior. All dates must use ISO format with timezone.
</Warning>

```python
# Good: "2024-01-19T00:00:00-08:00"
# Bad: "yesterday", "last week" (must be converted)

# The system prompt instructs the LLM to convert relative
# references to absolute ISO timestamps before tool calls
```

### Conversation Retrieval Strategy

The system prompt guides the LLM through a 5-step strategy:

1. **Assess the question** - Determine type (temporal, topic, person, etc.)
2. **Choose primary tool** - `get_conversations` for date-based, `vector_search` for topic-based
3. **Apply filters** - Use start_date/end_date when temporal bounds are known
4. **Request transcripts** - Only when detailed content is needed
5. **Cite sources** - Always cite conversations used in the answer

## LLM models used

Model names and their per-task assignments churn too fast for these docs. They
are selected via QoS profiles (`premium`, `max`, `fair_use`, `byok`) in
[`backend/utils/llm/model_config.py`](https://github.com/BasedHardware/omi/blob/main/backend/utils/llm/model_config.py)
— that file is the current authoritative set, including embeddings.

## Streaming Response Format

The backend streams responses in Server-Sent Events (SSE) format:

```
think: Searching conversations        # Tool call indicator
data: Yesterday you discussed...      # Response text chunks
done: {base64 encoded JSON}           # Final message with metadata
```

The Flutter app parses these to show:
- Loading indicators with tool names
- Streaming response text
- Final message with linked memories

### Voice answer completion and push

`process_voice_message_segment_stream` persists the AI message and registers one pending
notification with its response owner before exposing `done`. The shared terminal emitter
covers the completion sentinel, a staged error answer and graph exhaustion.
`VoiceAnswerStreamingResponse` dispatches from its `__call__` finalizer after transport
iteration returns or raises, so closing immediately at `done` cannot skip the push.
It closes nested generators in the iteration task to preserve their usage-context tokens;
cleanup and delivery are shielded from AnyIO disconnect cancellation.

Dispatch remains after transport send, preserving released clients' foreground ordering
and the existing plugin payload, saved message ID and `/chat/omi` destination. Missing
registration, account-deletion suppression and provider rejection retain the foreground
answer. The post-stream notification wait is bounded to two seconds. A timeout is
indeterminate: an executor request may finish later, so the owner does not retry.
Cancellation before answer registration sends nothing; cancellation afterward keeps the
already registered attempt. This is request-owned best-effort delivery, not a durable queue.

One content-free log correlates the message ID with `accepted` (at least one provider
receipt), `no_acceptance` (no recorded acceptance), `failed` (setup exception) or
`indeterminate` (timeout). A batch exception may hide an ambiguous provider result;
`no_acceptance` does not establish rejection. Token cleanup errors preserve any known
acceptance count. Provider acceptance does not prove iOS display. Repeated completion and
finalization within a request send once; existing message-ID collapse tags do not provide
global exactly-once delivery across separate requests.

Verification checklist:
- Close immediately at `done` and fully drain all three terminal branches through ASGI
  2.3/2.4 and the actual timeout middleware; send after transport without waiting before `done`.
- Keep the persisted ID, terminal ID and push ID equal; repeated completion sends once.
- Preserve `done` for rejected/absent registration, suppressed accounts, setup failures
  and timed-out sends; keep invalid-token cleanup, usage-context reset and temporary-file cleanup.
- Inspect message-correlated receipts without answer text or tokens; confirm visible
  background delivery separately on the released iOS client.

## Key File Locations

| Component | File Path |
|-----------|-----------|
| Chat Router | `backend/routers/chat.py` |
| LangGraph Router | `backend/utils/retrieval/graph.py` |
| Agentic System | `backend/utils/retrieval/agentic.py` |
| Tools Directory | `backend/utils/retrieval/tools/` |
| Conversation Tools | `backend/utils/retrieval/tools/conversation_tools.py` |
| Memory Tools | `backend/utils/retrieval/tools/memory_tools.py` |
| Calendar Tools | `backend/utils/retrieval/tools/calendar_tools.py` |
| App Tools Loader | `backend/utils/retrieval/tools/app_tools.py` |
| LLM Clients | `backend/utils/llm/clients.py` |
| Chat Prompts | `backend/utils/llm/chat.py` |
| Vector Database | `backend/database/vector_db.py` |

## Example: Question Flow

**User asks:** "What did I discuss with John yesterday about the project?"

<Steps>
  <Step title="Classification" icon="filter">
    `requires_context()` → **TRUE** (temporal + person + topic reference)

    Route to: `agentic_context_dependent_conversation`
  </Step>
  <Step title="Agent Decides Tools" icon="brain">
    System prompt provides: current datetime, tool descriptions

    Agent thinks: *"Need conversations from yesterday about project with John"*

    Agent calls: `search_conversations_tool`
    - `query`: "John project discussion"
    - `start_date`: "2024-01-19T00:00:00-08:00"
    - `end_date`: "2024-01-19T23:59:59-08:00"
  </Step>
  <Step title="Tool Execution" icon="gear">
    1. Embed query → `[0.012, -0.034, 0.056, ...]`
    2. Query Pinecone with uid filter + date range
    3. Fetch full conversations from Firestore
    4. Format for LLM context
  </Step>
  <Step title="Response Generation" icon="pen">
    LLM synthesizes answer with citations:

    *"Yesterday you discussed the Q1 roadmap with John[1]. He mentioned the frontend refactoring is ahead of schedule[1][2]..."*
  </Step>
  <Step title="Post-Processing" icon="wand-magic-sparkles">
    1. Extract citations → `memories_id: ["conv_456", "conv_789"]`
    2. Save message to Firestore
    3. Stream final response with linked conversation cards
  </Step>
</Steps>

## Related Documentation

<CardGroup cols={2}>
  <Card title="Chat Tools for Apps" icon="puzzle-piece" href="/doc/developer/apps/ChatTools">
    Learn how to build custom chat tools for your Omi apps
  </Card>
  <Card title="Storing Conversations" icon="database" href="./storing-conversations.md">
    How conversations and memories are stored
  </Card>
  <Card title="Backend Deep Dive" icon="server" href="/doc/how-omi-works/architecture">
    General backend architecture overview
  </Card>
  <Card title="Real-time Transcription" icon="microphone" href="./transcription.md">
    WebSocket transcription and STT providers
  </Card>
</CardGroup>


## Messaging provider adapters

Telegram and iMessage integrations consume the same `run_chat_turn` service as app
chat, with a provider adapter for webhook verification, message normalization and
reply delivery. Each linked channel has its own chat session and uses the shared
memory and task tools. Files use the existing chat file store; voice messages use
the existing prerecorded speech-to-text service before becoming a chat turn.

Provider webhooks are acknowledged after durable inbox admission. A separate worker
runs the turn, checks the active account link before delivery, and records provider
receipts. The adapter contract tests and sanitized payload replay suite live under
`backend/testing/messaging/`. The manual dev harness is separate from CI and uses
dedicated test accounts. This source integration does not establish live availability.

An MCP client with the user's `chat.read` Developer key can opt into voice-upload notices through `GET /v1/mcp/chat/wait`. Supply `wait_seconds` (1 to 50, default 20) and resume with `after` set to the last returned cursor. The response contains a `cursor` and `message_ids` for persisted human voice uploads on that account. Read their current contents through `GET /v1/mcp/chat`. Disconnects, capacity refusals, and a missed or expired notice are recoverable through the regular chat feed. The wake history holds at most 64 message IDs and expires two minutes after the last wait. Typed messages, AI answers, and ambient audio never enter the wake history.

### Pendant Lead Agent

One press of the pendant button goes to the user's Lead Agent. The pointer is `users/{uid}.lead_agent_key_id` (`PUT /v1/users/lead-agent`): an MCP API key id, or `agent:chatgpt` / `agent:claude`. A voice upload with `source=pendant` then goes to that agent. The transcript is saved as a normal human message with `routed_to_agent_key_id`, `routed_to_agent_name` and `delivery_status=pending`, and the stream sends `message:` then `routed:` (base64 JSON: `agent_key_id`, `agent_name`, `message_id`, `delivery_status`, and `delivery_error` and `reply` when the outcome is known within 6 seconds). `reply` is Omi's line in the chat, "Sent to ChatGPT" or why it did not go out. The server writes it only after the outcome is known, also when the app has hung up. Omi's model never runs. An agent that cannot listen (`VOICE_INBOX_UNSUPPORTED_AGENTS` in `config/mcp_agents.py`, today Instinct) is refused with a 400, and one chosen earlier reads as unset. If the key is gone or its agent cannot be reached, the upload falls back to the normal Omi answer. `BUTTON_TO_AGENT_ENABLED=false` gives every press back to Omi and keeps the choices people made.

**Who gets the button.** The first setup of any agent takes it, unless the user picked another working agent in the app (`users/{uid}.lead_agent_chosen`; a missing field counts as the user's pick). A repeated setup or a ChatGPT refresh never takes it from a working agent. The exception is a new key for the same agent: when the lead is a key the app made (`"<Agent> (Omi app)"`) and a newer app-made key with the same agent name is set up, the button and the last hour's pending prompts move to the newer key and `lead_agent_chosen` is kept. The app does the same when it opens, but until then presses would go to the replaced key. Deleting a key keeps the pointer, which reads as unset, so that the next Lead Agent takes over prompts from the last hour still pending for a replaced key that did not work. The move scans at most 500 chat rows and skips any row that changed since it was read. ChatGPT and Claude do not get such old prompts, because they would answer each one as if it was just said.

**Agents with an MCP API key** read `/v1/mcp/voice-inbox` with that key and the `chat.read` scope. The chat row is the durable record; a key-scoped Redis wake (`/wait`) and an optional signed webhook only speed up delivery. `/wait` looks in Redis once a second and holds no connection in between, so up to 40 agents can listen on each process; `wait_seconds=0` looks once, for agents that run a script every few seconds (Muse). A prompt becomes `delivered` on an ack or a webhook 2xx, and otherwise stays pending. Pending reads scan at most the 100 newest chat rows, so an older undelivered prompt is visible only in chat. `mcp_api_keys/{key_id}.voice_inbox` holds the mode, URL and listener status, with the webhook secret encrypted for its owner. Webhook targets must be public HTTPS; they are checked on save and pinned to a checked address on each send. `GET /v1/mcp/voice-inbox/guide` is the agent-facing contract, including signature verification. `GET /v1/mcp/voice-inbox/config` tells an agent its own delivery status and whether it is the Lead Agent (`is_lead_agent`, `active_lead_agent_name`). For an agent, `ready` in both config answers needs the Lead Agent role as well as a delivery setup, and `next_step` says what to ask the user while the role is missing. The self-test still reaches a key that is not the lead, so its answer carries the same fields. The app's key list keeps its own `voice_inbox.ready`, which is about delivery alone.

**`conversation.ready`** wakes an agent with an API key when a conversation can be read, so that it can get the context of an earlier prompt. The agent opts in with `PUT /v1/mcp/voice-inbox/events` (`mcp_api_keys/{key_id}.voice_inbox.events`), which needs `conversations.read` and a delivery setup, and touches neither the webhook secret nor the Lead Agent. `announce_conversation_ready` in `utils/webhooks.py` runs where the developer `memory_created` webhook does. A v3 conversation is announced from `v3/created.py` instead, once its notes are settled and visible. It skips discarded, locked and quietly repaired conversations. It reads the stored conversation again first (`as_sent`), but only when an agent asked for the event. It sends the ID and times only; matching a prompt to a conversation is the agent's job. Webhook agents get a signed POST, listeners get `conversation_ids` from `/wait`. Nothing is stored: a missed event is found again with `get_conversations` and `ingested_since`. Each finished conversation costs one query for the user's MCP keys. ChatGPT and Claude do not get this event.

**ChatGPT and Claude** hold no key. Each way in is a row in `users/{uid}/button_agents` (`database/button_agents.py`), with its secret encrypted for its owner.

- ChatGPT subscribes a chat to `button.pressed` over [MCP Events](https://developers.openai.com/plugins/build/mcp-events) (`utils/mcp_server/events.py`), after the user sends the message from `GET /v1/users/button-agents/chatgpt/setup` in that chat. Omi checks the callback with a signed challenge, accepts only OpenAI domains, and keeps a subscription for 24 hours; ChatGPT renews it by itself. The newest live chat gets the press. A subscription dies with its OAuth connection. A chat the user disconnects in the app (`DELETE /v1/users/button-agents/chatgpt`), or one beyond the ten newest, stays as a row with `ended_at` and no address for 30 days, so that ChatGPT's own renewal is refused instead of taking the button back.
- Claude has no inbound path but a routine with an API trigger. The user pastes the token and the trigger's address into the app (`PUT /v1/users/button-agents/claude`). They are saved only after a first test run starts.

Neither can fetch a missed prompt, so after three failed tries, a storage failure or a shutdown the user gets a push that says why. A deploy first gives a running delivery 4 seconds to end (`finish_on_shutdown` in `utils/executors.py`). Each try looks up the receiver again, because the user may have removed it. Claude is not retried once a request may have reached it, because it cannot tell a repeat from a new request. ChatGPT can, by the event id, but only in the same chat: after such a try no other receiver gets it. `delivered_count`, `failed_count`, `last_delivered_at` and `last_delivery_error` on the row show how delivery goes.

**Requests Omi cannot do.** In every other turn of the Omi chat, typed or spoken, Omi's model has the tool `send_to_agent` (`utils/agent_handoff.py`) if the flag `chat-agent-handoff` admits the account; `CHAT_AGENT_HANDOFF_TOOL_ENABLED=false` takes it away from everyone. The same flag decides who gets Omi's line in the chat about a press. It passes the message on at once only to the Lead Agent the person chose, or to an agent they said yes to before. The tool takes no text: the request is the person's own stored words. Only a follow-up also carries up to 2,000 characters of Omi's last answer, which can repeat text from web pages or emails. It goes as one line of JSON, marked as written by Omi and not to be followed. One turn sends one request at most, and then closes the phone's own message tools. The tool result says what happened, so that Omi never calls a request sent that is not.

- **Earlier words.** An agent that has only "yes, send it" cannot act. When Omi's model marks a message as such a follow-up (`routed_as_follow_up`), the prompt ends with what the person said in the same chat in the last 15 minutes and Omi's last answer, one JSON object per message with `said_by`, so that no text in a message can pass for another one. Otherwise words said to Omi alone stay with Omi. A request that got a no never goes along. One whose question is still open goes along only after a tap on Send under a card that says that recent messages are sent too. That closes its own card (`delivery_error: included`, `included_for_agent`, `included_in`): it can be sent or declined no more. When storage fails while one card is closed, that request keeps its card and stays, and the others still go. Omi's answers after a request that stays with Omi stay too, because they can repeat it, also when that request is up to a day older. When Omi cannot see the whole day, its answer stays. Every Claude run starts empty, so Claude always gets the prompts it had in that time.
- **In the chat.** Omi's answer carries an `agentHandoff` block (`messageId`, `agentId`, `agentName`, `task`, `summary`), or `connectAgent` when no agent is connected. The state is not in the block but on the person's message: `delivery_status`, and `delivery_error` (`not_connected`, `limit` or `failed`) while ChatGPT or Claude did not take it. `unconfirmed` means that ChatGPT or Claude may have it although no answer came back. That request cannot be sent again, and neither can a press with it move to a new Lead Agent, because it could then be done twice. `summary` is the whole text of a line the server wrote about a press. A client that draws the block leaves out a text equal to it, and Omi's model never sees that line.
- **An agent they name.** "Ask ChatGPT to book a table" goes to ChatGPT, whoever has the button (`named_agent`, `resolve_task_agent`). It needs the same yes as any other agent, and that yes leaves the button where the person put it. When the named agent is not connected, Omi says so and nobody gets the request. Omi asks when two connected agents have the name and neither has the button, and when the message has the name of another connected agent and the model named none ("cancel my ChatGPT plan"). A retry stays with the named agent (`asked_for_agent_by_name` on the message). A press of the pendant is different: it always goes to the agent with the button, whatever the words say.
- **The question.** For any other agent (the one Omi picked for the button, else the newest ChatGPT or Claude setup, else an agent with a key that listens now) nothing goes out. Omi's answer is "Send this to ChatGPT?" with an `askAgent` block (`messageId`, `agentId`, `agentName`, `task`), and the person taps Send or Not Now. The card says itself when recent chat messages go along (`earlierMessages`) and always that a yes also counts for later requests, so the consent does not depend on how Omi's model words the question. For a follow-up it is "Send this and what we said just before to ChatGPT?", because earlier messages go along: `POST /v1/users/lead-agent/answer` (`message_id`, `agent_key_id`, `send`). Only that tap sends it; Omi's model cannot say yes for them. A yes is remembered for that agent in `users/{uid}.agent_requests_agreed` until they disconnect it or choose Omi for the button. Disconnecting the chosen agent ends the choice too. A chat request never moves to another agent when a Lead Agent is replaced; only presses do. When the person chose Omi for the button, a yes gives the button to the agent instead. The card says that before the tap (`takesButton`), and the answer to the tap says that it happened (`took_button`), so the app can offer the way back. The message keeps what the card was about: the agent's connection, address and permissions (`asked_agent_version`) and the choice for the button (`asked_button_choice`). When the agent changed since, its name included, a yes sends nothing (409) and the person asks again, so nothing goes to a connection they did not see. When only the choice for the button changed, a yes sends that one request, and nothing is remembered. A no is `delivery_error: declined` on the message, and that message never goes along with a later one. A client that can show the question sends `X-Omi-Agent-Question: 1` with the chat request; for any other client Omi says where to choose the agent.
- **No agent yet.** Omi says "Connect an agent and I'll pass this on." and marks the message (`waits_for_agent`). When the person sets up an agent, nothing goes out by itself: the chat gets the question above for that agent and the newest such request of the last day. A client that cannot show the question is told to connect an agent and ask again.
- **Again.** `POST /v1/users/lead-agent/retry` (`message_id`) sends a message that ChatGPT or Claude did not take to the agent they named, else to the one that takes requests now, else to the same one again. It answers 409 when there is nothing to send.

`POST /v1/users/lead-agent/test` (10 per minute) lets the user test the Lead Agent from the app. It sends one `voice_prompt.test` with no retry and no chat row, and returns `ok`, `mode`, `status_code`, `error`, `latency_ms`, `test_id` and `agent_name`. For long-poll, `ok` also needs a listener seen in the last 90 seconds (`not_listening` otherwise); a key with no setup returns `not_configured`.
