import '../../integration_test/visual_audit/harness.dart';
import '../../integration_test/visual_audit/registry.dart';

/// Contiguous halves keep registry order and pick up new screens automatically.
/// Flutter schedules files in parallel, so each variant has two entry points.
enum AuditBatch {
  first,
  second;

  List<AuditScenario> get scenarios {
    final all = auditSuite.scenarios;
    final middle = all.length ~/ 2;
    return this == first ? all.sublist(0, middle) : all.sublist(middle);
  }
}
