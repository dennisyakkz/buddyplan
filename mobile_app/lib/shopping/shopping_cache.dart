import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:path_provider/path_provider.dart';

import '../core/api_client.dart';
import '../core/network_utils.dart';
import 'shopping.dart';
import 'shopping_api.dart';

/// Shopping without reception (REQ-MOB-095): the task views and their photos
/// on the phone, and marks made offline until they can be sent.
class ShoppingCache {
  static Directory? _dir;

  static Future<Directory> _root() async {
    if (_dir != null) return _dir!;
    final base = await getApplicationSupportDirectory();
    _dir = Directory('${base.path}/shopping');
    await Directory('${_dir!.path}/photos').create(recursive: true);
    return _dir!;
  }

  static String _key(int taskId, String date) => '$taskId|$date';

  static Future<File> _viewsFile() async =>
      File('${(await _root()).path}/views.json');
  static Future<File> _pendingFile() async =>
      File('${(await _root()).path}/pending.json');

  static Future<Map<String, dynamic>> _read(File f) async {
    try {
      if (await f.exists()) {
        return jsonDecode(await f.readAsString()) as Map<String, dynamic>;
      }
    } catch (_) {}
    return {};
  }

  static Future<void> _write(File f, Map<String, dynamic> data) =>
      f.writeAsString(jsonEncode(data));

  static Future<void> saveView(ShoppingTaskView view) async {
    final f = await _viewsFile();
    final all = await _read(f);
    all[_key(view.taskId, view.date)] = view.toJson();
    await _write(f, all);
  }

  static Future<ShoppingTaskView?> view(int taskId, String date) async {
    final raw = (await _read(await _viewsFile()))[_key(taskId, date)];
    return raw == null
        ? null
        : ShoppingTaskView.fromJson(raw as Map<String, dynamic>);
  }

  /// The view from the server, or the stored one with offline marks applied.
  static Future<ShoppingTaskView> load(int taskId, String date) async {
    await flush();
    try {
      final view = await ShoppingApi.instance.taskView(taskId, date);
      await saveView(view);
      await _cachePhotos(view);
      return view;
    } catch (e) {
      if (!isNetworkError(e)) rethrow;
      final stored = await view(taskId, date);
      if (stored == null) rethrow;
      return stored;
    }
  }

  /// Marks an item; offline it is kept and sent later (REQ-BE-192).
  static Future<ShoppingTaskView> mark(
      ShoppingTaskView view, ShoppingItem item, String? state) async {
    item.mark = state;
    await saveView(view);
    try {
      await flush();
      final fresh = await ShoppingApi.instance
          .mark(view.taskId, item.id!, view.date, state);
      await saveView(fresh);
      return fresh;
    } catch (e) {
      if (!isNetworkError(e)) rethrow;
      final f = await _pendingFile();
      final pending = await _read(f);
      pending['${_key(view.taskId, view.date)}|${item.id}'] = state;
      await _write(f, pending);
      return view;
    }
  }

  /// Sends the marks made offline, oldest first; stops at the first network error.
  static Future<void> flush() async {
    final f = await _pendingFile();
    final pending = await _read(f);
    if (pending.isEmpty) return;
    for (final key in pending.keys.toList()) {
      final parts = key.split('|');
      try {
        await ShoppingApi.instance.mark(int.parse(parts[0]),
            int.parse(parts[2]), parts[1], pending[key] as String?);
        pending.remove(key);
      } catch (e) {
        if (isNetworkError(e)) break;
        pending.remove(key); // the item or task is gone: drop it
      }
    }
    await _write(f, pending);
  }

  /// Keeps today's and tomorrow's shopping tasks of the person ready (REQ-MOB-095).
  static Future<void> prefetch(int personId) async {
    try {
      final now = DateTime.now();
      String iso(DateTime d) => d.toIso8601String().split('T').first;
      final rows = await ApiClient.instance.fetchTasks(
          iso(now), iso(now.add(const Duration(days: 1))),
          personId: personId);
      for (final r in rows.cast<Map<String, dynamic>>()) {
        if (r['shopping_list_id'] == null) continue;
        await load(int.parse(r['id'].toString()), r['date'] as String);
      }
    } catch (_) {
      // best effort; the next refresh tries again
    }
  }

  static Future<void> _cachePhotos(ShoppingTaskView view) async {
    for (final item in view.items) {
      if (item.photoUrl != null) await photoFile(item.photoUrl!);
    }
  }

  /// The photo on the phone, downloaded once with the login (REQ-BE-194).
  static Future<File?> photoFile(String url) async {
    final name = url.split('/').last;
    final file = File('${(await _root()).path}/photos/$name');
    if (await file.exists()) return file;
    try {
      await ApiClient.instance.dio.download(url, file.path,
          options: Options(receiveTimeout: const Duration(seconds: 30)));
      return file;
    } catch (_) {
      if (await file.exists()) await file.delete();
      return null;
    }
  }

  static Future<void> clear() async {
    try {
      final root = await _root();
      if (await root.exists()) await root.delete(recursive: true);
    } catch (_) {}
    _dir = null;
  }
}
