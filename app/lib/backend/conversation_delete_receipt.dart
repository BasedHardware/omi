// An independent refusal receipt distinguishes a failed preference cleanup from
// an interrupted DELETE. No account ID, conversation ID or content is stored.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/utils/logger.dart';

class ConversationDeleteReceipt {
  ConversationDeleteReceipt(this.owner, this.id, this.attempt);

  final String owner;
  final String id;
  final String attempt;

  Future<File> _file() async {
    final directory =
        Platform.isAndroid || Platform.isIOS ? await getApplicationSupportDirectory() : Directory.systemTemp;
    final name = sha256.convert(utf8.encode(jsonEncode([owner, id, attempt])));
    return File('${directory.path}/omi-refused-$name');
  }

  Future<void> record() async {
    try {
      await (await _file()).create();
    } catch (error) {
      Logger.debug('Conversation refusal receipt unavailable: ${error.runtimeType}');
    }
  }

  Future<bool> exists() async {
    try {
      return await (await _file()).exists();
    } catch (error) {
      Logger.debug('Conversation refusal receipt read failed: ${error.runtimeType}');
      return false;
    }
  }

  Future<void> clear() async {
    try {
      await (await _file()).delete();
    } catch (error) {
      Logger.debug('Conversation refusal receipt cleanup failed: ${error.runtimeType}');
    }
  }
}
