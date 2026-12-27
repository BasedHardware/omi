// Shared daily-recap fixtures for widget, unit and render tests. One recap with a headline and
// overview and no map, so cards render the same everywhere.

import 'package:omi/backend/schema/daily_summary.dart';

DailySummary sampleRecap() => DailySummary.fromJson({
      'id': 's1',
      'date': '2026-11-29',
      'created_at': '2026-11-30T03:00:00Z',
      'headline': 'A day of planning',
      'overview': 'You planned the launch.',
      'day_emoji': '🗓️',
      'stats': <String, dynamic>{},
      'highlights': <Object>[],
      'action_items': <Object>[],
    });
