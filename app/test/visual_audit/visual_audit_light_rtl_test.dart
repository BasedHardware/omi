// The smallest phone in light mode, laid out right to left.
import '../../integration_test/visual_audit/harness.dart';
import 'visual_audit_variants.dart';

void main() => drawEveryScreenAs(const AuditVariant('light-rtl', size: smallPhone, light: true, rtl: true));
