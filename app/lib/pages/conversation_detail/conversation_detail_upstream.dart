import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Remote kill switch: `true` restores a detail notify on every upstream provider tick.
const detailVmCacheOffFlag = 'detail_vm_cache_off';

bool detailVmCacheOff() {
  try {
    return AnalyticsManager().isBooleanFeatureEnabledCached(detailVmCacheOffFlag);
  } catch (_) {
    return false;
  }
}

/// Everything the open detail page reads from ConversationProvider and AppProvider. Equal
/// fingerprints mean an upstream tick changed nothing on this page, so it need not rebuild.
/// Replaced rows and lists compare by identity; the fields upstream edits in place are listed
/// (status, flags, folder, visibility, summary text, action items, speaker identities, enabled apps).
Object detailUpstreamFingerprint(
  ServerConversation? c, {
  required int speakerRevision,
  required List<App>? apps,
  required int pendingDeletes,
}) {
  final s = c?.structured;
  return (
    c,
    (c?.status, c?.discarded, c?.starred, c?.folderId, c?.visibility),
    (s, s?.title, s?.overview, s?.emoji, s == null ? 0 : Object.hashAll(s.actionItems.map(_actionItem))),
    (c?.transcriptSegments, c?.transcriptSegments.length, c?.appResults, c?.appResults.length),
    (c?.photos.length, c?.audioFiles.length, speakerRevision, pendingDeletes),
    (apps, apps?.length, apps?.where((app) => app.enabled).length),
  );
}

int _actionItem(ActionItem item) => Object.hash(item.description, item.completed, item.deleted);
