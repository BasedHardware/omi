// Test-only branch: which start-up order runs, and when each step happened.
import 'dart:io';

import 'package:path_provider/path_provider.dart';

enum StartOrder { main, notWaiting, afterPendant }

class StartMeasure {
  static StartOrder order = StartOrder.afterPendant;
  static File? _file;
  static final List<String> _early = [];

  /// The test script writes the order for the next start into this file: 0 main, 1 not waiting, 2 after the pendant.
  static Future<void> load() async {
    final folder = (await getApplicationDocumentsDirectory()).path;
    try {
      order = StartOrder.values[int.parse(File('$folder/start_measure_order').readAsStringSync().trim())];
    } catch (_) {
      mark('order_file_unreadable');
    }
    _file = File('$folder/start_measure_dart.log');
    mark('order_${order.name}');
  }

  static void mark(String event) {
    _early.add('${DateTime.now().millisecondsSinceEpoch} $pid dart $event\n');
    final file = _file;
    if (file == null) return;
    try {
      file.writeAsStringSync(_early.join(), mode: FileMode.append);
      _early.clear();
    } catch (_) {}
  }
}
