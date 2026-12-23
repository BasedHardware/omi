// Only synthetic fixtures use this helper. Tests bind their actual file contents
// so replacing a file invalidates the original confirmation during cleanup.
import 'package:crypto/crypto.dart';

String confirmedDigest([List<int> bytes = const [1, 2, 3]]) => sha256.convert(bytes).toString();
