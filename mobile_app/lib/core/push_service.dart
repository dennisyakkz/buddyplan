import 'dart:async';
import 'dart:convert';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';

import 'api_client.dart';
import 'preferences.dart';

/// The public Firebase values of the backend's own Firebase project (REQ-BE-105).
class FirebaseClientValues {
  final String projectId;
  final String appId;
  final String apiKey;
  final String senderId;

  const FirebaseClientValues({
    required this.projectId,
    required this.appId,
    required this.apiKey,
    required this.senderId,
  });

  /// From the backend's answer; null when notifications are not available.
  static FirebaseClientValues? fromServer(Map<String, dynamic> json) {
    if (json['available'] != true) return null;
    return FirebaseClientValues(
      projectId: json['project_id'] as String,
      appId: json['app_id'] as String,
      apiKey: json['api_key'] as String,
      senderId: json['sender_id'] as String,
    );
  }

  static FirebaseClientValues? decode(String? stored) {
    if (stored == null || stored.isEmpty) return null;
    try {
      return fromServer(
          {...jsonDecode(stored) as Map<String, dynamic>, 'available': true});
    } catch (_) {
      return null;
    }
  }

  String encode() => jsonEncode({
        'project_id': projectId,
        'app_id': appId,
        'api_key': apiKey,
        'sender_id': senderId,
      });

  @override
  bool operator ==(Object other) =>
      other is FirebaseClientValues && other.encode() == encode();

  @override
  int get hashCode => encode().hashCode;
}

/// A notification tap: what the app should open.
class PushTap {
  // task_approval | task_decided | test | guidance | guidance_alert | guidance_alert_done
  final String type;
  final int? taskId;
  final String? date;
  final int? alertId;

  const PushTap(this.type, this.taskId, this.date, {this.alertId});

  static PushTap? fromData(Map<String, dynamic> data) {
    final type = data['type'] as String?;
    if (type == null) return null;
    return PushTap(
        type, int.tryParse('${data['task_id'] ?? ''}'), data['date'] as String?,
        alertId: int.tryParse('${data['alert_id'] ?? ''}'));
  }
}

/// Firebase itself; replaced by a fake in tests.
abstract class PushPlatform {
  /// Starts Firebase. With [values] null it uses the project the Android side
  /// already started from the stored values. Returns false when Firebase
  /// cannot start.
  Future<bool> start(FirebaseClientValues? values);

  Future<bool> requestPermission();
  Future<String?> token();
  Stream<String> get tokenRefresh;
  Future<void> deleteToken();

  /// The notification that opened the app from closed, if any.
  Future<PushTap?> initialTap();
  Stream<PushTap> get taps;

  /// Notifications that arrive while the app is open; Android does not show
  /// these itself.
  Stream<({String title, String body, PushTap? tap})> get foreground;
}

/// The backend calls; replaced by a fake in tests.
abstract class PushApi {
  Future<Map<String, dynamic>> config();
  Future<void> register(String token);
  Future<void> unregister();
}

/// Where the Firebase values are kept between starts.
abstract class PushStore {
  String? read();
  Future<void> write(String? value);
}

/// Receiving notifications (REQ-MOB-060) and opening what they are about.
class PushService {
  final PushPlatform platform;
  final PushApi api;
  final PushStore store;
  final void Function(PushTap tap) onTap;
  final void Function(String title, String body, PushTap? tap) onForeground;

  bool _started = false;
  final _subscriptions = <StreamSubscription<dynamic>>[];

  PushService({
    required this.platform,
    required this.api,
    required this.store,
    required this.onTap,
    required this.onForeground,
  });

  bool get isStarted => _started;

  /// At app start: use the stored project (the Android side already started it).
  Future<void> startStored() async {
    if (_started || FirebaseClientValues.decode(store.read()) == null) return;
    if (!await _safely(() => platform.start(null))) return;
    _started = true;
    _listen();
    final tap = await platform.initialTap();
    if (tap != null) onTap(tap);
  }

  /// After login, and on every app start while logged in: fetch the backend's
  /// values, store them, start Firebase the first time, ask permission and
  /// register the token. Changed values take effect from the next start.
  Future<void> connect() async {
    FirebaseClientValues? values;
    try {
      values = FirebaseClientValues.fromServer(await api.config());
    } catch (_) {
      return; // offline: keep what we have
    }
    if (values == null) {
      await store.write(null);
      return;
    }
    final stored = FirebaseClientValues.decode(store.read());
    if (stored != values) await store.write(values.encode());
    // Running with another project: its token would be useless; next start.
    if (_started && stored != null && stored != values) return;
    if (!_started) {
      if (stored != null && stored != values) return; // next start
      if (!await _safely(() => platform.start(values))) return;
      _started = true;
      _listen();
    }
    if (!await _safely(platform.requestPermission)) return;
    final token = await platform.token();
    if (token != null) await _register(token);
  }

  /// Logging out unregisters the token and forgets the values.
  Future<void> disconnect() async {
    try {
      await api.unregister();
    } catch (_) {}
    if (_started) {
      await _safely(() async {
        await platform.deleteToken();
        return true;
      });
    }
    await store.write(null);
  }

  void _listen() {
    _subscriptions
      ..add(platform.tokenRefresh.listen(_register))
      ..add(platform.taps.listen(onTap))
      ..add(platform.foreground
          .listen((m) => onForeground(m.title, m.body, m.tap)));
  }

  Future<void> _register(String token) async {
    try {
      await api.register(token);
    } catch (err) {
      debugPrint('Registering the push token failed: $err');
    }
  }

  Future<bool> _safely(Future<bool> Function() action) async {
    try {
      return await action();
    } catch (err) {
      debugPrint('Firebase: $err');
      return false;
    }
  }

  void dispose() {
    for (final s in _subscriptions) {
      s.cancel();
    }
    _subscriptions.clear();
  }
}

// --- real implementations -----------------------------------------------------

class FirebasePushPlatform implements PushPlatform {
  FirebaseMessaging get _messaging => FirebaseMessaging.instance;

  @override
  Future<bool> start(FirebaseClientValues? values) async {
    if (values == null) {
      await Firebase.initializeApp();
    } else {
      await Firebase.initializeApp(
        options: FirebaseOptions(
          apiKey: values.apiKey,
          appId: values.appId,
          messagingSenderId: values.senderId,
          projectId: values.projectId,
        ),
      );
    }
    return true;
  }

  @override
  Future<bool> requestPermission() async {
    final settings = await _messaging.requestPermission();
    return settings.authorizationStatus == AuthorizationStatus.authorized ||
        settings.authorizationStatus == AuthorizationStatus.provisional;
  }

  @override
  Future<String?> token() => _messaging.getToken();

  @override
  Stream<String> get tokenRefresh => _messaging.onTokenRefresh;

  @override
  Future<void> deleteToken() => _messaging.deleteToken();

  @override
  Future<PushTap?> initialTap() async {
    final message = await _messaging.getInitialMessage();
    return message == null ? null : PushTap.fromData(message.data);
  }

  @override
  Stream<PushTap> get taps => FirebaseMessaging.onMessageOpenedApp
      .map((m) => PushTap.fromData(m.data))
      .where((t) => t != null)
      .cast<PushTap>();

  @override
  Stream<({String title, String body, PushTap? tap})> get foreground =>
      FirebaseMessaging.onMessage.map((m) => (
            title: m.notification?.title ?? '',
            body: m.notification?.body ?? '',
            tap: PushTap.fromData(m.data),
          ));
}

class HttpPushApi implements PushApi {
  @override
  Future<Map<String, dynamic>> config() => ApiClient.instance.fetchPushConfig();

  @override
  Future<void> register(String token) =>
      ApiClient.instance.registerPushToken(token);

  @override
  Future<void> unregister() => ApiClient.instance.unregisterPushToken();
}

class PrefsPushStore implements PushStore {
  @override
  String? read() => AppPreferences.pushOptions;

  @override
  Future<void> write(String? value) => AppPreferences.setPushOptions(value);
}
