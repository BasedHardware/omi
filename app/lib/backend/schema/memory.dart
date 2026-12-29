import 'package:omi/backend/schema/gen/memories_wire.g.dart' as wire;

enum MemoryCategory { system, interesting, manual, workflow }

enum MemoryVisibility { private, public, shared }

/// Semantic row kind used by the intent-backed `knowledge_ledger.v1` contract.
enum KnowledgeLedgerKind {
  fact('fact'),
  document('document'),
  trigger('trigger');

  const KnowledgeLedgerKind(this.apiValue);
  final String apiValue;

  static KnowledgeLedgerKind? tryParse(String? raw) {
    if (raw == null) return null;
    for (final kind in KnowledgeLedgerKind.values) {
      if (kind.apiValue == raw) return kind;
    }
    return null;
  }
}

/// Canonical product lifecycle layer (WS-G/Wave 36). Same string values as API `layer` / `memory_tier`.
enum MemoryLayer {
  shortTerm('short_term'),
  longTerm('long_term'),
  archive('archive');

  const MemoryLayer(this.apiValue);
  final String apiValue;

  static MemoryLayer? tryParse(String? raw) {
    if (raw == null) return null;
    for (final layer in MemoryLayer.values) {
      if (layer.apiValue == raw) return layer;
    }
    return null;
  }

  /// Reversible alias during WS-G client rename (Wave 36).
  static MemoryLayer? tierTryParse(String? raw) => tryParse(raw);
}

// Maps legacy category strings to new categories
MemoryCategory _parseMemoryCategory(String? category) {
  if (category == null) return MemoryCategory.system;
  if (category == 'manual') return MemoryCategory.manual;
  if (category == 'interesting') return MemoryCategory.interesting;
  if (category == 'system') return MemoryCategory.system;
  if (category == 'workflow') return MemoryCategory.workflow;
  // Legacy categories map to system (facts about user)
  if ([
    'core',
    'hobbies',
    'lifestyle',
    'interests',
    'work',
    'skills',
    'habits',
    'other',
  ].contains(category)) {
    return MemoryCategory.system;
  }
  // 'learnings' and 'auto' map to system as well
  return MemoryCategory.system;
}

// Phase 4.1 — Memory is kept as a deliberate adapter, not a typedef: it exposes Dart
// enums (MemoryCategory/MemoryVisibility/MemoryLayer) absent from GeneratedMemoryDB,
// normalizes layer/tier aliases in fromJson, and emits a bespoke toJson. The enums and
// helpers above are client-only and also stay.

class Memory {
  String id;
  String uid;
  String content;
  MemoryCategory category;
  DateTime createdAt;
  DateTime updatedAt;
  String? conversationId;
  bool reviewed;
  bool? userReview;
  bool manuallyAdded;
  bool edited;
  bool deleted;
  bool isDismissed;
  MemoryVisibility visibility;
  bool isLocked;
  bool isBaseline;

  /// The server returns this row to its signed-in owner and to no other reader.
  bool ownerOnly;
  final MemoryLayer? layer;
  final bool layerIsExplicit;

  /// Decoding remains tolerant for the whole Memories page; Siri excludes a
  /// malformed or contradictory tier on the individual row.
  final bool siriTierValid;
  final bool siriVisibilityValid;
  final String? primaryCaptureDevice;
  final List<String> captureDeviceIds;
  final String? ledgerSchemaVersion;
  final String? ledgerStatus;
  final KnowledgeLedgerKind? ledgerKind;
  final String? ledgerBody;
  final String? ledgerSlot;
  final String? subjectScope;
  final String? subjectEntityId;
  final String? supersededBy;
  final DateTime? invalidAt;

  /// Older compatibility responses can expire a memory without ledger invalidation.
  final DateTime? expiresAt;
  DateTime? get siriExpiryAt {
    if (invalidAt == null) return expiresAt;
    if (expiresAt == null) return invalidAt;
    return invalidAt!.isBefore(expiresAt!) ? invalidAt : expiresAt;
  }

  final DateTime? validAt;
  final bool intentBacked;
  final int curationWeight;

  /// Server-owned auxiliary state is retained for forward-compatible decoding.
  Map<String, dynamic>? arguments;
  final Map<String, dynamic> triggerCondition;
  final String? writeReason;
  final List<Map<String, dynamic>> evidence;

  Memory({
    required this.id,
    required this.uid,
    required this.content,
    required this.category,
    required this.createdAt,
    required this.updatedAt,
    this.conversationId,
    this.reviewed = false,
    this.userReview,
    this.manuallyAdded = false,
    this.edited = false,
    this.deleted = false,
    this.isDismissed = false,
    required this.visibility,
    this.isLocked = false,
    this.isBaseline = false,
    this.ownerOnly = false,
    this.layer,
    this.layerIsExplicit = false,
    this.siriTierValid = true,
    this.siriVisibilityValid = true,
    this.primaryCaptureDevice,
    this.captureDeviceIds = const [],
    this.ledgerSchemaVersion,
    this.ledgerStatus,
    this.ledgerKind,
    this.ledgerBody,
    this.ledgerSlot,
    this.subjectScope,
    this.subjectEntityId,
    this.supersededBy,
    this.invalidAt,
    this.expiresAt,
    this.validAt,
    this.intentBacked = false,
    this.curationWeight = 0,
    this.arguments,
    this.triggerCondition = const {},
    this.writeReason,
    this.evidence = const [],
  });

  /// Rows without a server assessment stay visible in the useful-now list so
  /// an older response cannot make memories disappear. They are rendered as
  /// unassessed and are not eligible for current claims or proactive use.
  /// A deleted row never re-enters the list, even when a legacy or cached row
  /// predates assessments entirely.
  bool get isUsefulNow => !deleted && !isHistoricalKnowledgeLedgerRow;

  /// Keep the person's own words and memories with another or unreadable active source.
  bool comesOnlyFromConversations(Set<String> ids) {
    if (ids.isEmpty || ((manuallyAdded || edited) && userReview != false)) return false;
    final direct = conversationId;
    // The server also copies the last conversation evidence ID into conversation_id,
    // even when that source is tombstoned. Only count a separate direct link once.
    var directIsEvidence = false;
    var matched = false;
    for (final entry in evidence) {
      final conversation = entry['source_type'] == 'conversation';
      final source = entry['source_id'];
      if (conversation && source == direct) directIsEvidence = true;
      if ((entry['redaction_status'] ?? 'active') != 'active') continue;
      if (!conversation || !ids.contains(source)) return false;
      matched = true;
    }
    if (direct != null && !directIsEvidence) return ids.contains(direct);
    return matched;
  }

  static DateTime? _parseOptionalDateTime(Object? value) {
    if (value is DateTime) return value;
    if (value is String && value.isNotEmpty) return DateTime.tryParse(value);
    return null;
  }

  bool get isKnowledgeLedger => ledgerSchemaVersion == 'knowledge_ledger.v1' && ledgerKind != null;

  bool get isCurrentKnowledgeLedgerRow =>
      isKnowledgeLedger &&
      intentBacked &&
      !deleted &&
      (ledgerStatus == null || ledgerStatus == 'active') &&
      invalidAt == null &&
      (supersededBy == null || supersededBy!.trim().isEmpty) &&
      userReview != false;

  bool get isHistoricalKnowledgeLedgerRow => isKnowledgeLedger && !isCurrentKnowledgeLedgerRow;

  bool get isLedgerPlaybook => isKnowledgeLedger && ledgerKind == KnowledgeLedgerKind.document;

  bool get isLedgerTrigger => isKnowledgeLedger && ledgerKind == KnowledgeLedgerKind.trigger;

  factory Memory.fromJson(Map<String, dynamic> json) {
    return Memory.fromGeneratedWireJson(json);
  }

  factory Memory.fromGeneratedWireJson(Map<String, dynamic> json) {
    final normalizedJson = Map<String, dynamic>.from(json);
    final rawLayer = normalizedJson['layer'] as String?;
    final rawTier = normalizedJson['tier'] as String?;
    final rawMemoryTier = normalizedJson['memory_tier'] as String?;
    final layerValue = MemoryLayer.tryParse(rawLayer);
    final tierValue = MemoryLayer.tryParse(rawTier);
    final memoryTierValue = MemoryLayer.tryParse(rawMemoryTier);
    // A bad Siri lifecycle field must not reject an otherwise valid app page.
    // The backend normally rejects an unknown canonical enum; if one reaches
    // this older-client decoder, keep the row visible but exclude it from Siri.
    final siriTierValid = (rawMemoryTier == null || memoryTierValue != null) &&
        [layerValue, tierValue, memoryTierValue].whereType<MemoryLayer>().toSet().length <= 1 &&
        normalizedJson['siri_tier_valid'] != false;
    normalizedJson['layer'] = (layerValue ?? tierValue ?? memoryTierValue ?? MemoryLayer.longTerm).apiValue;
    normalizedJson['memory_tier'] = (memoryTierValue ?? tierValue ?? layerValue ?? MemoryLayer.longTerm).apiValue;

    final generated = wire.GeneratedMemoryDB.fromJson(normalizedJson);
    final layerIsExplicit = layerValue != null || tierValue != null || memoryTierValue != null;
    final resolvedLayer = MemoryLayer.tryParse(generated.layer) ?? MemoryLayer.longTerm;

    return Memory(
      id: generated.id,
      uid: generated.uid,
      content: generated.content,
      category: _parseMemoryCategory(generated.category),
      createdAt: generated.createdAt,
      updatedAt: generated.updatedAt,
      conversationId: generated.conversationId,
      reviewed: generated.reviewed,
      userReview: generated.userReview,
      manuallyAdded: generated.manuallyAdded,
      edited: generated.edited,
      deleted: json['deleted'] as bool? ?? false,
      isDismissed: generated.isDismissed,
      visibility: generated.visibility != null
          ? (MemoryVisibility.values.asNameMap()[generated.visibility!] ?? MemoryVisibility.public)
          : MemoryVisibility.public,
      isLocked: generated.isLocked,
      isBaseline: json['is_baseline'] as bool? ?? false,
      ownerOnly: json['owner_only'] == true,
      layer: resolvedLayer,
      layerIsExplicit: layerIsExplicit,
      siriTierValid: siriTierValid,
      siriVisibilityValid: json['siri_visibility_valid'] != false &&
          (json['visibility'] == null || MemoryVisibility.values.asNameMap().containsKey(json['visibility'])),
      primaryCaptureDevice: generated.primaryCaptureDevice,
      captureDeviceIds: generated.captureDeviceIds ?? const [],
      ledgerSchemaVersion: generated.ledgerSchemaVersion,
      ledgerStatus: generated.ledgerStatus,
      ledgerKind: KnowledgeLedgerKind.tryParse(generated.kind),
      ledgerBody: generated.body,
      ledgerSlot: generated.slot,
      subjectScope: generated.subjectScope,
      subjectEntityId: generated.subjectEntityId,
      supersededBy: generated.supersededBy,
      invalidAt: generated.invalidAt,
      expiresAt: _parseOptionalDateTime(json['expires_at']),
      validAt: generated.validAt,
      intentBacked: generated.intentBacked,
      curationWeight: generated.curationWeight,
      arguments: generated.arguments == null ? null : Map<String, dynamic>.from(generated.arguments!),
      triggerCondition: generated.triggerCondition ?? const {},
      writeReason: generated.writeReason,
      evidence: generated.evidence?.map((item) => item.toJson()).toList(growable: false) ?? const [],
    );
  }

  Map<String, dynamic> toJson() {
    return {
      'id': id,
      'uid': uid,
      'content': content,
      'category': category.toString().split('.').last,
      'created_at': createdAt.toUtc().toIso8601String(),
      'updated_at': updatedAt.toUtc().toIso8601String(),
      'memory_id': conversationId,
      'conversation_id': conversationId,
      'reviewed': reviewed,
      'user_review': userReview,
      'manually_added': manuallyAdded,
      'edited': edited,
      'deleted': deleted,
      'is_dismissed': isDismissed,
      if (!siriTierValid) 'siri_tier_valid': false,
      if (!siriVisibilityValid) 'siri_visibility_valid': false,
      'visibility': visibility.name,
      'is_locked': isLocked,
      'is_baseline': isBaseline,
      if (ownerOnly) 'owner_only': true,
      if (ledgerSchemaVersion != null) 'ledger_schema_version': ledgerSchemaVersion,
      if (ledgerStatus != null) 'ledger_status': ledgerStatus,
      if (ledgerKind != null) 'kind': ledgerKind!.apiValue,
      if (ledgerBody != null) 'body': ledgerBody,
      if (ledgerSlot != null) 'slot': ledgerSlot,
      if (subjectScope != null) 'subject_scope': subjectScope,
      if (subjectEntityId != null) 'subject_entity_id': subjectEntityId,
      if (supersededBy != null) 'superseded_by': supersededBy,
      if (invalidAt != null) 'invalid_at': invalidAt!.toUtc().toIso8601String(),
      if (expiresAt != null) 'expires_at': expiresAt!.toUtc().toIso8601String(),
      if (validAt != null) 'valid_at': validAt!.toUtc().toIso8601String(),
      'intent_backed': intentBacked,
      'curation_weight': curationWeight,
      if (arguments != null) 'arguments': arguments,
      if (triggerCondition.isNotEmpty) 'trigger_condition': triggerCondition,
      if (writeReason != null) 'write_reason': writeReason,
      if (evidence.isNotEmpty) 'evidence': evidence,
      if (layerIsExplicit && layer != null) 'layer': layer!.apiValue,
    };
  }
}
