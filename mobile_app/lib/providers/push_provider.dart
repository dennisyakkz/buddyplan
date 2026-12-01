import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/push_service.dart';
import '../screens/tasks/approval_screen.dart';
import 'approval_provider.dart';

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
      appMessengerKey.currentState?.showSnackBar(SnackBar(
        content: Text(body.isEmpty ? title : body),
        action: tap?.type == 'task_approval'
            ? SnackBarAction(
                label: 'Bekijken', onPressed: () => openPushTap(ref, tap!))
            : null,
      ));
    },
  );
  ref.onDispose(service.dispose);
  return service;
});

/// An approval notification opens the approval screen; the others the Taken tab.
void openPushTap(Ref ref, PushTap tap) {
  ref.read(waitingApprovalsProvider.notifier).refresh();
  final navigator = appNavigatorKey.currentState;
  if (navigator == null) return;
  if (tap.type == 'task_approval' && tap.taskId != null && tap.date != null) {
    navigator.push(MaterialPageRoute(
      builder: (_) => ApprovalScreen(taskId: tap.taskId!, date: tap.date!),
    ));
    return;
  }
  navigator.popUntil((route) => route.isFirst);
  ref.read(mainTabRequestProvider.notifier).show(tasksTabIndex);
}
