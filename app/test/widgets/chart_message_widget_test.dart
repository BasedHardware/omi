import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/chart_message_widget.dart';

void main() {
  for (final type in ['line', 'bar']) {
    testWidgets('$type charts render each populated series with its own labels and signed bounds', (tester) async {
      final data = ChartData(type, 'Changes', [
        ChartDataset('Empty', []),
        ChartDataset('Losses', [ChartDataPoint('Tue', -7), ChartDataPoint('Wed', -4)]),
        ChartDataset('Net', [ChartDataPoint('Jan', -2), ChartDataPoint('Feb', 3)]),
      ]);
      await tester.pumpWidget(
          MaterialApp(home: Scaffold(body: SingleChildScrollView(child: ChartMessageWidget(chartData: data)))));
      expect(find.text('Empty'), findsNothing);
      expect(find.text('Losses'), findsOneWidget);
      expect(find.text('Net'), findsOneWidget);
      final charts = type == 'line'
          ? tester.widgetList<LineChart>(find.byType(LineChart)).map((w) => (w.data.minY, w.data.maxY))
          : tester.widgetList<BarChart>(find.byType(BarChart)).map((w) => (w.data.minY, w.data.maxY));
      expect(charts, hasLength(2));
      expect(charts.first.$1, lessThan(-7));
      expect(charts.first.$2, greaterThan(-4));
      expect(charts.last.$1, lessThan(-2));
      expect(charts.last.$2, greaterThan(3));
      expect(find.text('Tue'), findsOneWidget);
      expect(find.text('Jan'), findsOneWidget);
    });
  }
}
