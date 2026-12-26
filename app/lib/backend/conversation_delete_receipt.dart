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

  Future<File> _file({bool reserve = false}) async {
    final directory =
        Platform.isAndroid || Platform.isIOS ? await getApplicationSupportDirectory() : Directory.systemTemp;
    final name = sha256.convert(utf8.encode(jsonEncode([owner, id, attempt])));
    return File('${directory.path}/omi-${reserve ? 'pending' : 'refused'}-$name');
  }

  File? _reserved;

  // Allocate the directory entry before DELETE. If cleanup is refused later
  // we can rename an existing file even when new files cannot be created.
  Future<bool> reserve() async {
    try {
      _reserved = await (await _file(reserve: true)).create(exclusive: true);
      return true;
    } catch (error) {
      Logger.debug('Conversation receipt reservation failed: ${error.runtimeType}');
      return false;
    }
  }

  Future<void> release({bool interrupted = false}) async {
    try {
      final file = interrupted ? await _file(reserve: true) : _reserved;
      _reserved = null;
      if (file != null && await file.exists()) await file.delete();
    } catch (error) {
      Logger.debug('Conversation receipt release failed: ${error.runtimeType}');
    }
  }

  Future<void> record() async {
    try {
      final file = await _file();
      if (_reserved != null) {
        try {
          await _reserved!.rename(file.path);
        } on FileSystemException {
          // The directory may have disappeared since reservation. The receipt
          // is empty, so recreate it for the same attempt if storage allows.
          await file.create(recursive: true);
          await release();
        }
        _reserved = null;
      } else {
        await file.create(recursive: true);
      }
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
