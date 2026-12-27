CREATE TABLE grdb_migrations (identifier TEXT NOT NULL PRIMARY KEY);

CREATE TABLE "screenshots" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "timestamp" DATETIME NOT NULL, "appName" TEXT NOT NULL, "windowTitle" TEXT, "imagePath" TEXT NOT NULL, "ocrText" TEXT, "isIndexed" BOOLEAN NOT NULL DEFAULT 0, "focusStatus" TEXT, "extractedTasksJson" TEXT, "adviceJson" TEXT, "ocrDataJson" TEXT, "videoChunkPath" TEXT, "frameOffset" INTEGER, "embedding" BLOB, "skippedForBattery" BOOLEAN NOT NULL DEFAULT 0, "deviceName" TEXT, "clientDeviceId" TEXT, "screenActivitySyncState" INTEGER NOT NULL DEFAULT 0);

CREATE INDEX "idx_screenshots_timestamp" ON "screenshots"("timestamp");

CREATE INDEX "idx_screenshots_appName" ON "screenshots"("appName");

CREATE INDEX "idx_screenshots_isIndexed" ON "screenshots"("isIndexed");

CREATE TABLE "proactive_extractions" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "screenshotId" INTEGER REFERENCES "screenshots"("id") ON DELETE CASCADE, "type" TEXT NOT NULL, "content" TEXT NOT NULL, "category" TEXT, "confidence" DOUBLE, "reasoning" TEXT, "sourceApp" TEXT NOT NULL, "contextSummary" TEXT, "priority" TEXT, "isRead" BOOLEAN NOT NULL DEFAULT 0, "isDismissed" BOOLEAN NOT NULL DEFAULT 0, "backendId" TEXT, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL);

CREATE INDEX "idx_extractions_type" ON "proactive_extractions"("type");

CREATE INDEX "idx_extractions_screenshot" ON "proactive_extractions"("screenshotId");

CREATE INDEX "idx_extractions_synced" ON "proactive_extractions"("backendSynced");

CREATE INDEX "idx_extractions_created" ON "proactive_extractions"("createdAt");

CREATE INDEX "idx_extractions_type_created" ON "proactive_extractions"("type", "createdAt");

CREATE TABLE "focus_sessions" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "screenshotId" INTEGER REFERENCES "screenshots"("id") ON DELETE CASCADE, "status" TEXT NOT NULL, "appOrSite" TEXT NOT NULL, "description" TEXT NOT NULL, "message" TEXT, "durationSeconds" INTEGER, "backendId" TEXT, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "createdAt" DATETIME NOT NULL, "windowTitle" TEXT);

CREATE INDEX "idx_focus_created" ON "focus_sessions"("createdAt");

CREATE INDEX "idx_focus_status" ON "focus_sessions"("status");

CREATE INDEX "idx_focus_screenshot" ON "focus_sessions"("screenshotId");

CREATE INDEX "idx_focus_synced" ON "focus_sessions"("backendSynced");

CREATE VIRTUAL TABLE proactive_extractions_fts USING fts5(
    content,
    reasoning,
    contextSummary,
    content='proactive_extractions',
    content_rowid='id'
);

CREATE TRIGGER extractions_ai AFTER INSERT ON proactive_extractions BEGIN
    INSERT INTO proactive_extractions_fts(rowid, content, reasoning, contextSummary)
    VALUES (new.id, new.content, new.reasoning, new.contextSummary);
END;

CREATE TRIGGER extractions_ad AFTER DELETE ON proactive_extractions BEGIN
    INSERT INTO proactive_extractions_fts(proactive_extractions_fts, rowid, content, reasoning, contextSummary)
    VALUES ('delete', old.id, old.content, old.reasoning, old.contextSummary);
END;

CREATE TRIGGER extractions_au AFTER UPDATE ON proactive_extractions BEGIN
    INSERT INTO proactive_extractions_fts(proactive_extractions_fts, rowid, content, reasoning, contextSummary)
    VALUES ('delete', old.id, old.content, old.reasoning, old.contextSummary);
    INSERT INTO proactive_extractions_fts(rowid, content, reasoning, contextSummary)
    VALUES (new.id, new.content, new.reasoning, new.contextSummary);
END;

CREATE INDEX "idx_screenshots_videoChunkPath" ON "screenshots"("videoChunkPath");

CREATE VIRTUAL TABLE screenshots_fts USING fts5(
    ocrText,
    windowTitle,
    appName,
    content='screenshots',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER screenshots_ai AFTER INSERT ON screenshots BEGIN
    INSERT INTO screenshots_fts(rowid, ocrText, windowTitle, appName)
    VALUES (new.id, new.ocrText, new.windowTitle, new.appName);
END;

CREATE TRIGGER screenshots_ad AFTER DELETE ON screenshots BEGIN
    INSERT INTO screenshots_fts(screenshots_fts, rowid, ocrText, windowTitle, appName)
    VALUES ('delete', old.id, old.ocrText, old.windowTitle, old.appName);
END;

CREATE TRIGGER screenshots_au AFTER UPDATE ON screenshots BEGIN
    INSERT INTO screenshots_fts(screenshots_fts, rowid, ocrText, windowTitle, appName)
    VALUES ('delete', old.id, old.ocrText, old.windowTitle, old.appName);
    INSERT INTO screenshots_fts(rowid, ocrText, windowTitle, appName)
    VALUES (new.id, new.ocrText, new.windowTitle, new.appName);
END;

CREATE TABLE migration_status (
        name TEXT PRIMARY KEY,
        completed INTEGER DEFAULT 0,
        processedCount INTEGER DEFAULT 0,
        startedAt DATETIME,
        completedAt DATETIME
    );

CREATE TABLE "transcription_sessions" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "startedAt" DATETIME NOT NULL, "finishedAt" DATETIME, "source" TEXT NOT NULL, "language" TEXT NOT NULL DEFAULT 'en', "timezone" TEXT NOT NULL DEFAULT 'UTC', "inputDeviceName" TEXT, "status" TEXT NOT NULL DEFAULT 'recording', "retryCount" INTEGER NOT NULL DEFAULT 0, "lastError" TEXT, "backendId" TEXT, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL, "finalizationStrategy" TEXT, "finalizationReason" TEXT, "finalizationStartedAt" DATETIME, "finalizationCompletedAt" DATETIME, "clientConversationId" TEXT, "conversationRole" TEXT NOT NULL DEFAULT 'ambient', "captureAttemptId" TEXT, "title" TEXT, "overview" TEXT, "emoji" TEXT, "category" TEXT, "actionItemsJson" TEXT, "eventsJson" TEXT, "geolocationJson" TEXT, "photosJson" TEXT, "appsResultsJson" TEXT, "conversationStatus" TEXT DEFAULT 'in_progress', "discarded" BOOLEAN DEFAULT 0, "deleted" BOOLEAN DEFAULT 0, "isLocked" BOOLEAN DEFAULT 0, "starred" BOOLEAN DEFAULT 0, "folderId" TEXT, "serverUpdatedAt" DATETIME, "cacheCompleteness" TEXT NOT NULL DEFAULT 'list', "clientProcessingJson" TEXT, "sectionsJson" TEXT, "localSummaryJson" TEXT, "captureGroupJson" TEXT, "visibility" TEXT);

CREATE TABLE "transcription_segments" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "sessionId" INTEGER NOT NULL REFERENCES "transcription_sessions"("id") ON DELETE CASCADE, "speaker" INTEGER NOT NULL, "text" TEXT NOT NULL, "startTime" DOUBLE NOT NULL, "endTime" DOUBLE NOT NULL, "segmentOrder" INTEGER NOT NULL, "createdAt" DATETIME NOT NULL, "segmentId" TEXT, "speakerLabel" TEXT, "isUser" BOOLEAN DEFAULT 0, "personId" TEXT, "translationsJson" TEXT, "speakerLabelSource" TEXT);

CREATE INDEX "idx_sessions_status" ON "transcription_sessions"("status");

CREATE INDEX "idx_sessions_synced" ON "transcription_sessions"("backendSynced");

CREATE INDEX "idx_segments_session" ON "transcription_segments"("sessionId");

CREATE INDEX "idx_sessions_client_conversation" ON "transcription_sessions"("clientConversationId");

CREATE TABLE "live_notes" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "sessionId" INTEGER NOT NULL REFERENCES "transcription_sessions"("id") ON DELETE CASCADE, "text" TEXT NOT NULL, "timestamp" DATETIME NOT NULL, "isAiGenerated" BOOLEAN NOT NULL DEFAULT 1, "segmentStartOrder" INTEGER, "segmentEndOrder" INTEGER, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL);

CREATE INDEX "idx_live_notes_session" ON "live_notes"("sessionId");

CREATE INDEX "idx_sessions_backendId" ON "transcription_sessions"("backendId");

CREATE INDEX "idx_sessions_conversationStatus" ON "transcription_sessions"("conversationStatus");

CREATE INDEX "idx_sessions_starred" ON "transcription_sessions"("starred");

CREATE TABLE "task_dedup_log" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "deletedTaskId" TEXT NOT NULL, "deletedDescription" TEXT NOT NULL, "keptTaskId" TEXT NOT NULL, "keptDescription" TEXT NOT NULL, "reason" TEXT NOT NULL, "deletedAt" DATETIME NOT NULL);

CREATE INDEX "idx_dedup_log_deleted_at" ON "task_dedup_log"("deletedAt");

CREATE TABLE "memories" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "backendId" TEXT UNIQUE, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "content" TEXT NOT NULL, "category" TEXT NOT NULL, "tagsJson" TEXT, "visibility" TEXT NOT NULL DEFAULT 'private', "reviewed" BOOLEAN NOT NULL DEFAULT 0, "userReview" BOOLEAN, "manuallyAdded" BOOLEAN NOT NULL DEFAULT 0, "scoring" TEXT, "source" TEXT, "conversationId" TEXT, "screenshotId" INTEGER REFERENCES "screenshots"("id") ON DELETE SET NULL, "confidence" DOUBLE, "reasoning" TEXT, "sourceApp" TEXT, "contextSummary" TEXT, "currentActivity" TEXT, "inputDeviceName" TEXT, "isRead" BOOLEAN NOT NULL DEFAULT 0, "isDismissed" BOOLEAN NOT NULL DEFAULT 0, "deleted" BOOLEAN NOT NULL DEFAULT 0, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL, "windowTitle" TEXT, "headline" TEXT, "tier" TEXT NOT NULL DEFAULT 'long_term', "tierIsExplicit" BOOLEAN NOT NULL DEFAULT 0, "primaryCaptureDevice" TEXT, "captureDeviceIdsJson" TEXT, "ledgerMetadataJson" TEXT, "ledgerEvidenceJson" TEXT, "ledgerEvidenceRevision" DATETIME, "expiresAt" DATETIME, "isLocked" BOOLEAN);

CREATE INDEX "idx_memories_backend_id" ON "memories"("backendId");

CREATE INDEX "idx_memories_created" ON "memories"("createdAt");

CREATE INDEX "idx_memories_category" ON "memories"("category");

CREATE INDEX "idx_memories_synced" ON "memories"("backendSynced");

CREATE INDEX "idx_memories_screenshot" ON "memories"("screenshotId");

CREATE INDEX "idx_memories_deleted" ON "memories"("deleted");

CREATE TABLE "action_items" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "backendId" TEXT UNIQUE, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "description" TEXT NOT NULL, "completed" BOOLEAN NOT NULL DEFAULT 0, "deleted" BOOLEAN NOT NULL DEFAULT 0, "source" TEXT, "conversationId" TEXT, "priority" TEXT, "category" TEXT, "dueAt" DATETIME, "screenshotId" INTEGER REFERENCES "screenshots"("id") ON DELETE SET NULL, "confidence" DOUBLE, "sourceApp" TEXT, "contextSummary" TEXT, "currentActivity" TEXT, "metadataJson" TEXT, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL, "tagsJson" TEXT, "deletedBy" TEXT, "embedding" BLOB, "windowTitle" TEXT, "relevanceScore" INTEGER, "scoredAt" DATETIME, "agentStatus" TEXT, "agentSessionName" TEXT, "agentPrompt" TEXT, "agentPlan" TEXT, "agentStartedAt" DATETIME, "agentCompletedAt" DATETIME, "agentEditedFilesJson" TEXT, "chatSessionId" TEXT, sortOrder INTEGER, indentLevel INTEGER, fromStaged BOOLEAN NOT NULL DEFAULT 0, recurrenceRule TEXT, recurrenceParentId TEXT, "canonicalTaskId" TEXT, "taskStatus" TEXT, "taskOwner" TEXT, "goalId" TEXT, "workstreamId" TEXT, "dueConfidence" DOUBLE, "provenanceJson" TEXT, "supersededBy" TEXT, "completedAt" DATETIME, "isLocked" BOOLEAN);

CREATE INDEX "idx_action_items_backend_id" ON "action_items"("backendId");

CREATE INDEX "idx_action_items_created" ON "action_items"("createdAt");

CREATE INDEX "idx_action_items_completed" ON "action_items"("completed");

CREATE INDEX "idx_action_items_synced" ON "action_items"("backendSynced");

CREATE INDEX "idx_action_items_deleted" ON "action_items"("deleted");

CREATE INDEX "idx_action_items_due" ON "action_items"("dueAt");

CREATE VIRTUAL TABLE action_items_fts USING fts5(
    description,
    content='action_items',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER action_items_fts_ai AFTER INSERT ON action_items BEGIN
    INSERT INTO action_items_fts(rowid, description)
    VALUES (new.id, new.description);
END;

CREATE TRIGGER action_items_fts_ad AFTER DELETE ON action_items BEGIN
    INSERT INTO action_items_fts(action_items_fts, rowid, description)
    VALUES ('delete', old.id, old.description);
END;

CREATE TRIGGER action_items_fts_au AFTER UPDATE ON action_items BEGIN
    INSERT INTO action_items_fts(action_items_fts, rowid, description)
    VALUES ('delete', old.id, old.description);
    INSERT INTO action_items_fts(rowid, description)
    VALUES (new.id, new.description);
END;

CREATE TABLE "ai_user_profiles" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "profileText" TEXT NOT NULL, "dataSourcesUsed" INTEGER NOT NULL, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "generatedAt" DATETIME NOT NULL);

CREATE INDEX "idx_ai_user_profiles_generated" ON "ai_user_profiles"("generatedAt");

CREATE TABLE "observations" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "screenshotId" INTEGER REFERENCES "screenshots"("id") ON DELETE SET NULL, "appName" TEXT NOT NULL, "contextSummary" TEXT NOT NULL, "currentActivity" TEXT NOT NULL, "hasTask" BOOLEAN NOT NULL DEFAULT 0, "taskTitle" TEXT, "sourceCategory" TEXT, "sourceSubcategory" TEXT, "metadataJson" TEXT, "createdAt" DATETIME NOT NULL);

CREATE INDEX "idx_observations_created" ON "observations"("createdAt");

CREATE INDEX "idx_observations_app" ON "observations"("appName");

CREATE INDEX "idx_observations_screenshot" ON "observations"("screenshotId");

CREATE INDEX idx_screenshots_missing_embedding
    ON screenshots(id) WHERE embedding IS NULL AND ocrText IS NOT NULL;

CREATE INDEX idx_action_items_active_agent
    ON action_items(agentStatus)
    WHERE agentStatus IS NOT NULL AND agentStatus NOT IN ('completed', 'failed');

CREATE TABLE "goals" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "backendId" TEXT UNIQUE, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "title" TEXT NOT NULL, "goalDescription" TEXT, "goalType" TEXT NOT NULL DEFAULT 'boolean', "targetValue" DOUBLE NOT NULL DEFAULT 1.0, "currentValue" DOUBLE NOT NULL DEFAULT 0.0, "minValue" DOUBLE NOT NULL DEFAULT 0.0, "maxValue" DOUBLE NOT NULL DEFAULT 100.0, "unit" TEXT, "isActive" BOOLEAN NOT NULL DEFAULT 1, "completedAt" DATETIME, "deleted" BOOLEAN NOT NULL DEFAULT 0, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL);

CREATE TABLE "staged_tasks" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "backendId" TEXT UNIQUE, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "description" TEXT NOT NULL, "completed" BOOLEAN NOT NULL DEFAULT 0, "deleted" BOOLEAN NOT NULL DEFAULT 0, "source" TEXT, "conversationId" TEXT, "priority" TEXT, "category" TEXT, "tagsJson" TEXT, "deletedBy" TEXT, "dueAt" DATETIME, "screenshotId" INTEGER REFERENCES "screenshots"("id") ON DELETE SET NULL, "confidence" DOUBLE, "sourceApp" TEXT, "windowTitle" TEXT, "contextSummary" TEXT, "currentActivity" TEXT, "metadataJson" TEXT, "embedding" BLOB, "relevanceScore" INTEGER, "scoredAt" DATETIME, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL);

CREATE INDEX "idx_staged_tasks_backend_id" ON "staged_tasks"("backendId");

CREATE INDEX "idx_staged_tasks_score" ON "staged_tasks"("relevanceScore");

CREATE INDEX "idx_staged_tasks_created" ON "staged_tasks"("createdAt");

CREATE INDEX "idx_staged_tasks_completed" ON "staged_tasks"("completed");

CREATE INDEX "idx_staged_tasks_deleted" ON "staged_tasks"("deleted");

CREATE VIRTUAL TABLE staged_tasks_fts USING fts5(
    description,
    content='staged_tasks',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER staged_tasks_fts_ai AFTER INSERT ON staged_tasks BEGIN
    INSERT INTO staged_tasks_fts(rowid, description)
    VALUES (new.id, new.description);
END;

CREATE TRIGGER staged_tasks_fts_ad AFTER DELETE ON staged_tasks BEGIN
    INSERT INTO staged_tasks_fts(staged_tasks_fts, rowid, description)
    VALUES ('delete', old.id, old.description);
END;

CREATE TRIGGER staged_tasks_fts_au AFTER UPDATE OF description ON staged_tasks BEGIN
    INSERT INTO staged_tasks_fts(staged_tasks_fts, rowid, description)
    VALUES ('delete', old.id, old.description);
    INSERT INTO staged_tasks_fts(rowid, description)
    VALUES (new.id, new.description);
END;

CREATE TABLE "indexed_files" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "path" TEXT NOT NULL, "filename" TEXT NOT NULL, "fileExtension" TEXT, "fileType" TEXT NOT NULL, "sizeBytes" INTEGER NOT NULL, "folder" TEXT NOT NULL, "depth" INTEGER NOT NULL, "createdAt" DATETIME, "modifiedAt" DATETIME, "indexedAt" DATETIME NOT NULL);

CREATE UNIQUE INDEX "idx_indexed_files_path" ON "indexed_files"("path");

CREATE INDEX "idx_indexed_files_type" ON "indexed_files"("fileType");

CREATE INDEX "idx_indexed_files_folder" ON "indexed_files"("folder");

CREATE INDEX "idx_indexed_files_ext" ON "indexed_files"("fileExtension");

CREATE INDEX "idx_indexed_files_modified" ON "indexed_files"("modifiedAt");

CREATE TABLE "task_chat_messages" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "taskId" TEXT NOT NULL, "acpSessionId" TEXT, "messageId" TEXT NOT NULL, "sender" TEXT NOT NULL, "messageText" TEXT NOT NULL, "contentBlocksJson" TEXT, "embedding" BLOB, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL, "backendSynced" BOOLEAN NOT NULL DEFAULT 0, "backendMessageId" TEXT, resourcesJson TEXT);

CREATE INDEX "idx_task_chat_messages_taskId" ON "task_chat_messages"("taskId");

CREATE UNIQUE INDEX "idx_task_chat_messages_messageId" ON "task_chat_messages"("messageId");

CREATE INDEX "idx_task_chat_messages_created" ON "task_chat_messages"("taskId", "createdAt");

CREATE INDEX idx_task_chat_messages_unsynced
    ON task_chat_messages (taskId)
    WHERE backendSynced = 0;

CREATE INDEX idx_task_chat_messages_embedding
    ON task_chat_messages (taskId)
    WHERE embedding IS NOT NULL;

CREATE VIRTUAL TABLE task_chat_messages_fts USING fts5(
        messageText,
        content='task_chat_messages',
        content_rowid='id'
    );

CREATE TRIGGER task_chat_messages_ai AFTER INSERT ON task_chat_messages BEGIN
        INSERT INTO task_chat_messages_fts(rowid, messageText)
        VALUES (new.id, new.messageText);
    END;

CREATE TRIGGER task_chat_messages_ad AFTER DELETE ON task_chat_messages BEGIN
        INSERT INTO task_chat_messages_fts(task_chat_messages_fts, rowid, messageText)
        VALUES ('delete', old.id, old.messageText);
    END;

CREATE TRIGGER task_chat_messages_au AFTER UPDATE ON task_chat_messages BEGIN
        INSERT INTO task_chat_messages_fts(task_chat_messages_fts, rowid, messageText)
        VALUES ('delete', old.id, old.messageText);
        INSERT INTO task_chat_messages_fts(rowid, messageText)
        VALUES (new.id, new.messageText);
    END;

CREATE TABLE "local_kg_nodes" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "nodeId" TEXT NOT NULL UNIQUE, "label" TEXT NOT NULL, "nodeType" TEXT NOT NULL, "aliasesJson" TEXT, "sourceFileIds" TEXT, "createdAt" DATETIME NOT NULL, "updatedAt" DATETIME NOT NULL);

CREATE TABLE "local_kg_edges" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "edgeId" TEXT NOT NULL UNIQUE, "sourceNodeId" TEXT NOT NULL, "targetNodeId" TEXT NOT NULL, "label" TEXT NOT NULL, "createdAt" DATETIME NOT NULL);

CREATE TABLE "dropped_artifacts" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "reason" TEXT NOT NULL, "sourceType" TEXT NOT NULL, "appName" TEXT, "windowTitle" TEXT, "categoriesJson" TEXT NOT NULL, "timestamp" DATETIME NOT NULL, "createdAt" DATETIME NOT NULL);

CREATE INDEX "idx_dropped_artifacts_timestamp" ON "dropped_artifacts"("timestamp");

CREATE INDEX "idx_memories_tier" ON "memories"("tier");

CREATE TABLE abandoned_video_chunks (
  videoChunkPath TEXT PRIMARY KEY NOT NULL
);

CREATE INDEX idx_screenshots_screen_activity_sync
ON screenshots(screenActivitySyncState, id)
WHERE screenActivitySyncState IN (0, 1);

CREATE TABLE local_embeddings (
  sourceKind TEXT NOT NULL CHECK(sourceKind IN ('screenshot', 'transcript_chunk', 'memory')),
  sourceId INTEGER NOT NULL,
  modelId TEXT NOT NULL,
  dimension INTEGER NOT NULL CHECK(dimension > 0),
  textSha256 TEXT NOT NULL,
  vector BLOB NOT NULL CHECK(length(vector) = dimension * 4),
  createdAt DOUBLE NOT NULL,
  UNIQUE(sourceKind, sourceId, modelId)
);

CREATE INDEX local_embeddings_model ON local_embeddings(modelId, dimension, sourceKind, sourceId);

CREATE TRIGGER local_embeddings_screenshot_delete AFTER DELETE ON screenshots BEGIN
  DELETE FROM local_embeddings WHERE sourceKind = 'screenshot' AND sourceId = old.id;
END;

CREATE TRIGGER local_embeddings_screenshot_text_update AFTER UPDATE OF ocrText, appName, windowTitle ON screenshots BEGIN
  DELETE FROM local_embeddings WHERE sourceKind = 'screenshot' AND sourceId = old.id;
END;

CREATE TABLE transcript_chunks (
  id INTEGER PRIMARY KEY,
  sessionId INTEGER NOT NULL REFERENCES transcription_sessions(id) ON DELETE CASCADE,
  chunkIndex INTEGER NOT NULL,
  text TEXT NOT NULL,
  textSha256 TEXT NOT NULL,
  startedAt DATETIME NOT NULL,
  sourceSegmentCount INTEGER NOT NULL DEFAULT 0,
  sourceMaxSegmentId INTEGER NOT NULL DEFAULT 0,
  UNIQUE(sessionId, chunkIndex)
);

CREATE INDEX transcript_chunks_session ON transcript_chunks(sessionId, chunkIndex);

CREATE VIRTUAL TABLE transcript_chunks_fts USING fts5(
  text, content='transcript_chunks', content_rowid='id'
);

CREATE TRIGGER transcript_chunks_ai AFTER INSERT ON transcript_chunks BEGIN
  INSERT INTO transcript_chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER transcript_chunks_ad AFTER DELETE ON transcript_chunks BEGIN
  INSERT INTO transcript_chunks_fts(transcript_chunks_fts, rowid, text)
  VALUES ('delete', old.id, old.text);
END;

CREATE TRIGGER transcript_chunks_au AFTER UPDATE OF text ON transcript_chunks BEGIN
  INSERT INTO transcript_chunks_fts(transcript_chunks_fts, rowid, text)
  VALUES ('delete', old.id, old.text);
  INSERT INTO transcript_chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER local_embeddings_transcript_delete AFTER DELETE ON transcript_chunks BEGIN
  DELETE FROM local_embeddings WHERE sourceKind = 'transcript_chunk' AND sourceId = old.id;
END;

CREATE TRIGGER local_embeddings_transcript_text_update AFTER UPDATE OF text, textSha256 ON transcript_chunks BEGIN
  DELETE FROM local_embeddings WHERE sourceKind = 'transcript_chunk' AND sourceId = old.id;
END;

CREATE VIRTUAL TABLE memories_fts USING fts5(
  content, content='memories', content_rowid='id'
);

CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
  INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content)
  VALUES ('delete', old.id, old.content);
END;

CREATE TRIGGER memories_au AFTER UPDATE OF content ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content)
  VALUES ('delete', old.id, old.content);
  INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER local_embeddings_memory_delete AFTER DELETE ON memories BEGIN
  DELETE FROM local_embeddings WHERE sourceKind = 'memory' AND sourceId = old.id;
END;

CREATE TRIGGER local_embeddings_memory_text_update AFTER UPDATE OF content ON memories
WHEN old.content IS NOT new.content
BEGIN
  DELETE FROM local_embeddings WHERE sourceKind = 'memory' AND sourceId = old.id;
END;

CREATE TABLE "subject_bindings" (
  referenceHash TEXT PRIMARY KEY,
  bucketID TEXT,
  subjectKind TEXT NOT NULL,
  subjectID TEXT NOT NULL,
  workstreamID TEXT,
  confidence DOUBLE NOT NULL,
  source TEXT NOT NULL,
  occurrenceCount INTEGER NOT NULL DEFAULT 1,
  createdAt DATETIME NOT NULL,
  updatedAt DATETIME NOT NULL
);

CREATE INDEX idx_subject_bindings_bucket ON subject_bindings(bucketID);

INSERT INTO grdb_migrations (identifier) VALUES
  ('createScreenshots'),
  ('createScreenshotsFTS'),
  ('createProactiveExtractions'),
  ('createFocusSessions'),
  ('addOcrDataJson'),
  ('createExtractionsFTS'),
  ('addVideoChunkColumns'),
  ('rebuildFTSWithAppName'),
  ('createNormalizedOCR'),
  ('createTranscriptionStorage'),
  ('addTranscriptionFinalizationMetadata'),
  ('addTranscriptionClientConversationId'),
  ('addTranscriptionConversationRole'),
  ('addTranscriptionCaptureAttemptId'),
  ('createLiveNotes'),
  ('expandTranscriptionSchema'),
  ('createTaskDedupLog'),
  ('createMemoriesTable'),
  ('createActionItemsTable'),
  ('addActionItemTagsJson'),
  ('addActionItemDeletedBy'),
  ('addActionItemEmbedding'),
  ('createActionItemsFTS'),
  ('createAIUserProfiles'),
  ('clearAIUserProfilesV1'),
  ('clearAIUserProfilesV2'),
  ('addActionItemWindowTitle'),
  ('createObservations'),
  ('addMemoryWindowTitle'),
  ('addFocusSessionWindowTitle'),
  ('backfillActionItemDueAt'),
  ('addActionItemRelevanceScore'),
  ('backfillRelevanceScoreSequential'),
  ('fixRelevanceScoreDuplicates'),
  ('reassignRelevanceScoresDescending'),
  ('deleteOrphanedUnsyncedActionItems'),
  ('addScreenshotEmbedding'),
  ('addOCRTextEmbedding'),
  ('addAgentSessionFields'),
  ('addSkippedForBattery'),
  ('switchToScreenshotEmbeddings'),
  ('reEmbedWithTaskTypes'),
  ('dropNormalizedOCRTables'),
  ('resumeEmbeddingBackfill'),
  ('fullEmbeddingBackfillV2'),
  ('createGoalsTable'),
  ('addActionItemChatSessionId'),
  ('createStagedTasksTable'),
  ('createStagedTasksFTS'),
  ('migrateAITasksToStaged'),
  ('addActionItemSortOrder'),
  ('deleteOrphanedUnsyncedMemories'),
  ('addActionItemFromStaged'),
  ('createIndexedFiles'),
  ('createTaskChatMessages'),
  ('addActionItemRecurrence'),
  ('deleteOrphanScreenshots'),
  ('addMemoryHeadline'),
  ('createLocalKnowledgeGraph'),
  ('addSegmentTranslations'),
  ('createDroppedArtifacts'),
  ('addMemoryTier'),
  ('addMemoryTierIsExplicit'),
  ('addCaptureDeviceProvenance'),
  ('addTaskChatMessageResources'),
  ('addConversationCacheAuthority'),
  ('addCanonicalTaskContractV1'),
  ('addScreenshotDeviceProvenance'),
  ('createContextBucketsAndProactivityLedger'),
  ('addContextVisitHandles'),
  ('addBucketFactWorkstreamTag'),
  ('addWorkstreamAssignmentsAndCandidates'),
  ('addProactiveCandidatesRetentionIndex'),
  ('addContextVisitOutcomeStartedAtIndex'),
  ('quarantineAbandonedVideoChunks'),
  ('addScreenActivitySyncState'),
  ('addMemoryLedgerMetadata'),
  ('addMemoryLedgerEvidence'),
  ('addMemoryLedgerEvidenceRevision'),
  ('clearFabricatedActionItemTombstones'),
  ('addClientProcessingProjection'),
  ('addConversationSummarySections'),
  ('addConversationLocalSummary'),
  ('addConversationCaptureGroup'),
  ('addSiriMemoryExpiry'),
  ('addSiriEligibilityState'),
  ('createLocalEmbeddings'),
  ('createTranscriptChunksAndMemoriesFTS'),
  ('retireLegacyProactivity'),
  ('v20261022_speaker_label_source');
