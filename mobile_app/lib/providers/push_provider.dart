import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/push_service.dart';
import '../screens/guidance/alert_screen.dart';
import '../screens/guidance/now_screen.dart';
import '../screens/tasks/approval_screen.dart';
import 'approval_provider.dart';
import 'guidance_provider.dart';

/// For opening screens from a notification tap (REQ-MOB-061).
final appNavigatorKey = GlobalKey<NavigatorState>();
final appMessengerKey = GlobalKey<ScaffoldMessengerState>();

final pushPlatformProvider =
    Provider<PushPlatform>((ref) => FirebasePushPlatform());

final pushServiceProvider = Provider<PushService>((ref) {
  final service = PushService(
    platform: ref.read(pushPlatformProvider),
    api: HttpPushApi(),
    store: PrefsPushStore(),
    onTap: (tap) => openPushTap(ref, tap),
    onForeground: (title, body, tap) {
      ref.read(waitingApprovalsProvider.notifier).refresh();
      if (tap != null && tap.type.startsWith('guidance')) {
        ref.read(guidanceProvider.notifier).refresh();
      }
      appMessengerKey.currentState?.showSnackBar(SnackBar(
        content: Text(body.isEmpty ? title : body),
        action: tap != null && screenForTap(tap) != null
            ? SnackBarAction(
                label: 'Bekijken', onPressed: () => openPushTap(ref, tap))
            : null,
      ));
    },
  );
  ref.onDispose(service.dispose);
  return service;
});

/// The screen a notification opens: the approval screen (REQ-MOB-061), the
/// 'now' screen (REQ-MOB-080) or a caregiver's alert (REQ-MOB-081); null for
/// the Taken tab.
Widget? screenForTap(PushTap tap) {
  switch (tap.type) {
    case 'task_approval':
      if (tap.taskId == null || tap.date == null) return null;
      return ApprovalScreen(taskId: tap.taskId!, date: tap.date!);
    case 'guidance':
      return const NowScreenPage();
    case 'guidance_alert':
    case 'guidance_alert_done':
      return tap.alertId == null ? null : AlertScreen(alertId: tap.alertId!);
  }
  return null;
}

void openPushTap(Ref ref, PushTap tap) {
  ref.read(waitingApprovalsProvider.notifier).refresh();
  if (tap.type.startsWith('guidance')) {
    ref.read(guidanceProvider.notifier).refresh();
  }
  final navigator = appNavigatorKey.currentState;
  if (navigator == null) return;
  final screen = screenForTap(tap);
  if (screen != null) {
    navigator.push(MaterialPageRoute(builder: (_) => screen));
    return;
  }
  navigator.popUntil((route) => route.isFirst);
  ref.read(mainTabRequestProvider.notifier).show(tasksTabIndex);
}
