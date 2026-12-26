// Counts the dart:io file work the code under test does on this isolate, for the
// work-budget harnesses (SCA-9455): every synchronous File/Directory call and every
// directory listing, sync or async. Async calls other than listings run on the IO
// thread and are not counted.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

/// Receives each counted call with the path it touched.
abstract interface class IoCounter {
  /// A synchronous File or Directory call (including `listSync`, `statSync`, `existsSync`).
  void syncCall(String path);

  /// A directory listing, `list()` or `listSync()`.
  void listing(String path);
}

final class CountingIOOverrides extends IOOverrides {
  CountingIOOverrides(this.counts);
  final IoCounter counts;

  @override
  Directory createDirectory(String path) => CountingDirectory(super.createDirectory(path), counts);

  @override
  File createFile(String path) => CountingFile(super.createFile(path), counts);

  @override
  FileStat statSync(String path) {
    counts.syncCall(path);
    return super.statSync(path);
  }

  /// The SDK's default answers `notFound` for every path once any IOOverrides is installed (seen on
  /// Flutter 3.44.5), so code that asks `FileSystemEntity.type` would skip real files. Ask without
  /// overrides (install these with IOOverrides.runWithIOOverrides, never IOOverrides.global): an async call does not block this isolate and is not counted.
  @override
  Future<FileSystemEntityType> fseGetType(String path, bool followLinks) =>
      Zone.root.run(() => FileSystemEntity.type(path, followLinks: followLinks));

  @override
  FileSystemEntityType fseGetTypeSync(String path, bool followLinks) {
    counts.syncCall(path);
    return super.fseGetTypeSync(path, followLinks);
  }
}

class CountingDirectory implements Directory {
  CountingDirectory(this._d, this._c);
  final Directory _d;
  final IoCounter _c;

  @override
  Stream<FileSystemEntity> list({bool recursive = false, bool followLinks = true}) {
    _c.listing(path);
    return _d.list(recursive: recursive, followLinks: followLinks);
  }

  @override
  List<FileSystemEntity> listSync({bool recursive = false, bool followLinks = true}) {
    _c.listing(path);
    _c.syncCall(path);
    return _d.listSync(recursive: recursive, followLinks: followLinks);
  }

  T _sync<T>(T Function() call) {
    _c.syncCall(path);
    return call();
  }

  @override
  String get path => _d.path;
  @override
  Uri get uri => _d.uri;
  @override
  Directory get absolute => _d.absolute;
  @override
  Directory get parent => _d.parent;
  @override
  bool get isAbsolute => _d.isAbsolute;
  @override
  Future<Directory> create({bool recursive = false}) => _d.create(recursive: recursive);
  @override
  void createSync({bool recursive = false}) => _sync(() => _d.createSync(recursive: recursive));
  @override
  Future<Directory> createTemp([String? prefix]) => _d.createTemp(prefix);
  @override
  Directory createTempSync([String? prefix]) => _sync(() => _d.createTempSync(prefix));
  @override
  Future<String> resolveSymbolicLinks() => _d.resolveSymbolicLinks();
  @override
  String resolveSymbolicLinksSync() => _sync(_d.resolveSymbolicLinksSync);
  @override
  Future<Directory> rename(String newPath) => _d.rename(newPath);
  @override
  Directory renameSync(String newPath) => _sync(() => _d.renameSync(newPath));
  @override
  Future<FileSystemEntity> delete({bool recursive = false}) => _d.delete(recursive: recursive);
  @override
  void deleteSync({bool recursive = false}) => _sync(() => _d.deleteSync(recursive: recursive));
  @override
  Future<bool> exists() => _d.exists();
  @override
  bool existsSync() => _sync(_d.existsSync);
  @override
  Future<FileStat> stat() => _d.stat();
  @override
  FileStat statSync() => _sync(_d.statSync);
  @override
  Stream<FileSystemEvent> watch({int events = FileSystemEvent.all, bool recursive = false}) =>
      _d.watch(events: events, recursive: recursive);
  @override
  String toString() => _d.toString();
}

class CountingFile implements File {
  CountingFile(this._f, this._c);
  final File _f;
  final IoCounter _c;

  T _sync<T>(T Function() call) {
    _c.syncCall(_f.path);
    return call();
  }

  @override
  String get path => _f.path;
  @override
  Uri get uri => _f.uri;
  @override
  File get absolute => _f.absolute;
  @override
  Directory get parent => _f.parent;
  @override
  bool get isAbsolute => _f.isAbsolute;
  @override
  Future<File> create({bool recursive = false, bool exclusive = false}) =>
      _f.create(recursive: recursive, exclusive: exclusive);
  @override
  void createSync({bool recursive = false, bool exclusive = false}) =>
      _sync(() => _f.createSync(recursive: recursive, exclusive: exclusive));
  @override
  Future<File> rename(String newPath) => _f.rename(newPath);
  @override
  File renameSync(String newPath) => _sync(() => _f.renameSync(newPath));
  @override
  Future<File> copy(String newPath) => _f.copy(newPath);
  @override
  File copySync(String newPath) => _sync(() => _f.copySync(newPath));
  @override
  Future<int> length() => _f.length();
  @override
  int lengthSync() => _sync(_f.lengthSync);
  @override
  Future<DateTime> lastAccessed() => _f.lastAccessed();
  @override
  DateTime lastAccessedSync() => _sync(_f.lastAccessedSync);
  @override
  Future setLastAccessed(DateTime time) => _f.setLastAccessed(time);
  @override
  void setLastAccessedSync(DateTime time) => _sync(() => _f.setLastAccessedSync(time));
  @override
  Future<DateTime> lastModified() => _f.lastModified();
  @override
  DateTime lastModifiedSync() => _sync(_f.lastModifiedSync);
  @override
  Future setLastModified(DateTime time) => _f.setLastModified(time);
  @override
  void setLastModifiedSync(DateTime time) => _sync(() => _f.setLastModifiedSync(time));
  @override
  Future<RandomAccessFile> open({FileMode mode = FileMode.read}) => _f.open(mode: mode);
  @override
  RandomAccessFile openSync({FileMode mode = FileMode.read}) => _sync(() => _f.openSync(mode: mode));
  @override
  Stream<List<int>> openRead([int? start, int? end]) => _f.openRead(start, end);
  @override
  IOSink openWrite({FileMode mode = FileMode.write, Encoding encoding = utf8}) =>
      _f.openWrite(mode: mode, encoding: encoding);
  @override
  Future<Uint8List> readAsBytes() => _f.readAsBytes();
  @override
  Uint8List readAsBytesSync() => _sync(_f.readAsBytesSync);
  @override
  Future<String> readAsString({Encoding encoding = utf8}) => _f.readAsString(encoding: encoding);
  @override
  String readAsStringSync({Encoding encoding = utf8}) => _sync(() => _f.readAsStringSync(encoding: encoding));
  @override
  Future<List<String>> readAsLines({Encoding encoding = utf8}) => _f.readAsLines(encoding: encoding);
  @override
  List<String> readAsLinesSync({Encoding encoding = utf8}) => _sync(() => _f.readAsLinesSync(encoding: encoding));
  @override
  Future<File> writeAsBytes(List<int> bytes, {FileMode mode = FileMode.write, bool flush = false}) =>
      _f.writeAsBytes(bytes, mode: mode, flush: flush);
  @override
  void writeAsBytesSync(List<int> bytes, {FileMode mode = FileMode.write, bool flush = false}) =>
      _sync(() => _f.writeAsBytesSync(bytes, mode: mode, flush: flush));
  @override
  Future<File> writeAsString(String contents,
          {FileMode mode = FileMode.write, Encoding encoding = utf8, bool flush = false}) =>
      _f.writeAsString(contents, mode: mode, encoding: encoding, flush: flush);
  @override
  void writeAsStringSync(String contents,
          {FileMode mode = FileMode.write, Encoding encoding = utf8, bool flush = false}) =>
      _sync(() => _f.writeAsStringSync(contents, mode: mode, encoding: encoding, flush: flush));
  @override
  Future<bool> exists() => _f.exists();
  @override
  bool existsSync() => _sync(_f.existsSync);
  @override
  Future<FileSystemEntity> delete({bool recursive = false}) => _f.delete(recursive: recursive);
  @override
  void deleteSync({bool recursive = false}) => _sync(() => _f.deleteSync(recursive: recursive));
  @override
  Future<String> resolveSymbolicLinks() => _f.resolveSymbolicLinks();
  @override
  String resolveSymbolicLinksSync() => _sync(_f.resolveSymbolicLinksSync);
  @override
  Future<FileStat> stat() => _f.stat();
  @override
  FileStat statSync() => _sync(_f.statSync);
  @override
  Stream<FileSystemEvent> watch({int events = FileSystemEvent.all, bool recursive = false}) =>
      _f.watch(events: events, recursive: recursive);
  @override
  String toString() => _f.toString();
}
