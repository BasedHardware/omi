import 'package:flutter/material.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/ui/ui.dart';

/// The end of an Offline Sync history list while older recordings remain in
/// wal_index.sqlite (SCA-6336). The next page loads when this spinner actually
/// becomes visible, not when it is built: a viewport builds sliver children it
/// never shows. Its key carries the loaded count, so a page too short to push
/// it off screen still triggers the next one.
class SyncedHistoryFooterSliver extends StatelessWidget {
  const SyncedHistoryFooterSliver({super.key, required this.pager});

  final SyncedHistoryPager pager;

  @override
  Widget build(BuildContext context) => SliverToBoxAdapter(child: SyncedHistoryFooter(pager: pager));
}

class SyncedHistoryFooter extends StatelessWidget {
  const SyncedHistoryFooter({super.key, required this.pager});

  final SyncedHistoryPager pager;

  @override
  Widget build(BuildContext context) {
    return VisibilityDetector(
      key: ValueKey('synced_history_footer_${pager.older.length}'),
      onVisibilityChanged: (info) {
        if (info.visibleFraction > 0) pager.loadMore();
      },
      child: const Padding(
        key: ValueKey('synced_history_footer'),
        padding: EdgeInsets.symmetric(vertical: 20),
        child: Center(child: OmiSpinner(size: OmiSpinnerSize.small)),
      ),
    );
  }
}
