import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/ui/ui.dart';

class ChartMessageWidget extends StatelessWidget {
  final ChartData chartData;

  const ChartMessageWidget({super.key, required this.chartData});

  Color _parseColor(String? hex) {
    // A series without a colour is drawn in the neutral accent (INV-UI-1), not a default blue.
    if (hex == null || hex.isEmpty) return OmiColors.accent;
    hex = hex.replaceFirst('#', '');
    if (hex.length == 6) hex = 'FF$hex';
    return Color(int.parse(hex, radix: 16));
  }

  @override
  Widget build(BuildContext context) {
    final datasets = chartData.datasets.where((d) => d.dataPoints.isNotEmpty).toList();
    if (datasets.isEmpty) {
      return const SizedBox.shrink();
    }

    return Container(
      margin: const EdgeInsets.symmetric(vertical: 8),
      padding: const EdgeInsets.fromLTRB(12, 16, 16, 12),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.textPrimary.withValues(alpha: 0.06)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            chartData.title,
            style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600),
          ),
          for (final dataset in datasets) ...[
            const SizedBox(height: 20),
            if (chartData.datasets.length > 1 && dataset.label.isNotEmpty)
              Padding(
                  padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
                  child: Text(dataset.label, style: OmiType.footnote)),
            SizedBox(
                height: 200, child: chartData.chartType == 'bar' ? _buildBarChart(dataset) : _buildLineChart(dataset)),
          ],
        ],
      ),
    );
  }

  int _labelInterval(List<ChartDataPoint> points) {
    if (points.isEmpty) return 1;
    double avgLen = points.map((p) => p.label.length).reduce((a, b) => a + b) / points.length;
    if (points.length <= 4) return 1;
    if (avgLen <= 4) return points.length > 12 ? 2 : 1;
    if (avgLen <= 7) return points.length > 7 ? 2 : 1;
    // Long labels — show first, last, and a few in between
    return (points.length / 4).ceil().clamp(2, points.length);
  }

  Widget _bottomLabel(String text, int idx, int total, int interval) {
    // Always show first and last; otherwise respect interval
    bool show = idx == 0 || idx == total - 1 || idx % interval == 0;
    if (!show) return const SizedBox.shrink();
    return SizedBox(
      width: 48,
      child: Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Text(
          text,
          style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          textAlign: TextAlign.center,
        ),
      ),
    );
  }

  Widget _buildLineChart(ChartDataset dataset) {
    final color = _parseColor(dataset.color);
    final points = dataset.dataPoints;

    double minY = points.map((p) => p.value).reduce((a, b) => a < b ? a : b);
    double maxY = points.map((p) => p.value).reduce((a, b) => a > b ? a : b);
    double padding = (maxY - minY) * 0.15;
    if (padding == 0) padding = 1;
    minY = minY < 0 ? minY - padding : (minY - padding).clamp(0, double.infinity);
    maxY = maxY + padding;

    return LineChart(
      LineChartData(
        minY: minY,
        maxY: maxY,
        gridData: FlGridData(
          show: true,
          drawVerticalLine: false,
          horizontalInterval: _niceInterval(minY, maxY),
          getDrawingHorizontalLine: (value) =>
              FlLine(color: OmiColors.textPrimary.withValues(alpha: 0.06), strokeWidth: 1),
        ),
        titlesData: FlTitlesData(
          topTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
          rightTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
          bottomTitles: AxisTitles(
            sideTitles: SideTitles(
              showTitles: true,
              reservedSize: 32,
              interval: 1,
              getTitlesWidget: (value, meta) {
                int idx = value.toInt();
                if (idx < 0 || idx >= points.length) return const SizedBox.shrink();
                return _bottomLabel(points[idx].label, idx, points.length, _labelInterval(points));
              },
            ),
          ),
          leftTitles: AxisTitles(
            sideTitles: SideTitles(
              showTitles: true,
              reservedSize: 42,
              interval: _niceInterval(minY, maxY),
              getTitlesWidget: (value, meta) {
                if (value == meta.max || value == meta.min) return const SizedBox.shrink();
                return Text(_formatValue(value), style: OmiType.caption.copyWith(color: OmiColors.textTertiary));
              },
            ),
          ),
        ),
        borderData: FlBorderData(show: false),
        lineTouchData: LineTouchData(
          touchTooltipData: LineTouchTooltipData(
            getTooltipColor: (_) => OmiColors.surface2,
            tooltipRoundedRadius: OmiRadius.sm,
            getTooltipItems: (spots) {
              return spots.map((spot) {
                int idx = spot.x.toInt();
                String label = idx >= 0 && idx < points.length ? points[idx].label : '';
                return LineTooltipItem(
                  '$label\n${_formatValue(spot.y)}',
                  OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
                );
              }).toList();
            },
          ),
        ),
        lineBarsData: [
          LineChartBarData(
            spots: List.generate(points.length, (i) => FlSpot(i.toDouble(), points[i].value)),
            isCurved: true,
            curveSmoothness: 0.25,
            color: color,
            barWidth: 2.5,
            isStrokeCapRound: true,
            dotData: FlDotData(
              show: points.length <= 14,
              getDotPainter: (spot, percent, barData, index) =>
                  FlDotCirclePainter(radius: 3, color: color, strokeWidth: 0),
            ),
            belowBarData: BarAreaData(
              show: true,
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [color.withValues(alpha: 0.25), color.withValues(alpha: 0.0)],
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildBarChart(ChartDataset dataset) {
    final color = _parseColor(dataset.color);
    final points = dataset.dataPoints;

    final low = points.fold(0.0, (min, p) => p.value < min ? p.value : min);
    final high = points.fold(0.0, (max, p) => p.value > max ? p.value : max);
    final padding = (high - low) * 0.15;
    final minY = low < 0 ? low - padding : 0.0;
    final maxY = padding == 0
        ? 1.0
        : high > 0
            ? high + padding
            : 0.0;

    return BarChart(
      BarChartData(
        minY: minY,
        maxY: maxY,
        gridData: FlGridData(
          show: true,
          drawVerticalLine: false,
          horizontalInterval: _niceInterval(minY, maxY),
          getDrawingHorizontalLine: (value) =>
              FlLine(color: OmiColors.textPrimary.withValues(alpha: 0.06), strokeWidth: 1),
        ),
        titlesData: FlTitlesData(
          topTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
          rightTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
          bottomTitles: AxisTitles(
            sideTitles: SideTitles(
              showTitles: true,
              reservedSize: 32,
              getTitlesWidget: (value, meta) {
                int idx = value.toInt();
                if (idx < 0 || idx >= points.length) return const SizedBox.shrink();
                return _bottomLabel(points[idx].label, idx, points.length, _labelInterval(points));
              },
            ),
          ),
          leftTitles: AxisTitles(
            sideTitles: SideTitles(
              showTitles: true,
              reservedSize: 42,
              interval: _niceInterval(minY, maxY),
              getTitlesWidget: (value, meta) {
                if (value == meta.max || value == meta.min) return const SizedBox.shrink();
                return Text(_formatValue(value), style: OmiType.caption.copyWith(color: OmiColors.textTertiary));
              },
            ),
          ),
        ),
        borderData: FlBorderData(show: false),
        barTouchData: BarTouchData(
          touchTooltipData: BarTouchTooltipData(
            getTooltipColor: (_) => OmiColors.surface2,
            tooltipRoundedRadius: OmiRadius.sm,
            getTooltipItem: (group, groupIndex, rod, rodIndex) {
              int idx = group.x;
              String label = idx >= 0 && idx < points.length ? points[idx].label : '';
              return BarTooltipItem(
                '$label\n${_formatValue(rod.toY)}',
                OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
              );
            },
          ),
        ),
        barGroups: List.generate(
          points.length,
          (i) => BarChartGroupData(
            x: i,
            barRods: [
              BarChartRodData(
                toY: points[i].value,
                color: color,
                width: points.length <= 7 ? 20 : (points.length <= 14 ? 12 : 8),
                borderRadius: const BorderRadius.vertical(top: Radius.circular(4)),
              ),
            ],
          ),
        ),
      ),
    );
  }

  double _niceInterval(double min, double max) {
    double range = max - min;
    if (range <= 0) return 1;
    double rawInterval = range / 5;
    double magnitude = 1;
    while (rawInterval > 10) {
      rawInterval /= 10;
      magnitude *= 10;
    }
    while (rawInterval < 1) {
      rawInterval *= 10;
      magnitude /= 10;
    }
    if (rawInterval <= 1.5) return 1 * magnitude;
    if (rawInterval <= 3.5) return 2.5 * magnitude;
    if (rawInterval <= 7.5) return 5 * magnitude;
    return 10 * magnitude;
  }

  String _formatValue(double value) {
    if (value >= 1000000) return '${(value / 1000000).toStringAsFixed(1)}M';
    if (value >= 1000) return '${(value / 1000).toStringAsFixed(1)}K';
    if (value == value.roundToDouble()) return value.toInt().toString();
    return value.toStringAsFixed(1);
  }
}
