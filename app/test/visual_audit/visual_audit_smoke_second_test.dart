import '../../integration_test/visual_audit/harness.dart';
import '../../integration_test/visual_audit/registry.dart';
import 'visual_audit_batches.dart';

void main() => runAuditScenarios(auditSuite, only: AuditBatch.second.scenarios);
