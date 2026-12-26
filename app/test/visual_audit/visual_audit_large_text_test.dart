// The largest iOS accessibility text on the smallest phone, in dark mode.
import '../../integration_test/visual_audit/harness.dart';
import 'visual_audit_variants.dart';

void main() => drawEveryScreenAs(const AuditVariant('large-text', size: smallPhone, textScale: 3.1));
