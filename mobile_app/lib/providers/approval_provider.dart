import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/api_client.dart';
import '../core/network_utils.dart';
import 'auth_provider.dart';

/// A reported task occurrence waiting for approval (REQ-BE-036).
class TaskApproval {
  final int taskId;
  final String title;
  final String icon;
  final String personName;
  final DateTime date;
  final DateTime? reportedAt;
  final String status; // waiting | approved | rejected

  /// 'Deze taak is al bevestigd door …' once someone decided.
  final String? message;

  const TaskApproval({
    required this.taskId,
    required this.title,
    required this.icon,
    required this.personName,
    required this.date,
    required this.reportedAt,
    required this.status,
    this.message,
  });

  bool get isWaiting => status == 'waiting';

  String get dateIso => date.toIso8601String().split('T').first;

  /// '<person> heeft taak "<task>" uitgevoerd' (REQ-MOB-061).
  String get text => '$personName heeft taak "$title" uitgevoerd';

  factory TaskApproval.fromJson(Map<String, dynamic> json) => TaskApproval(
        taskId: json['task_id'] as int,
        title: json['title'] as String,
        icon: (json['icon'] as String?) ?? 'default',
        personName: json['person_name'] as String,
        date: DateTime.parse(json['date'] as String),
        reportedAt: json['reported_at'] == null
            ? null
            : DateTime.parse(json['reported_at'] as String).toLocal(),
        status: json['status'] as String,
        message: json['message'] as String?,
      );
}

/// The approval calls; replaced by a fake in tests.
abstract class ApprovalApi {
  Future<List<TaskApproval>> waiting();
  Future<TaskApproval> get(int taskId, String date);
  Future<void> decide(int taskId, String date, bool approve);
}

class _HttpApprovalApi implements ApprovalApi {
  ApiClient get _api => ApiClient.instance;

  @override
  Future<List<TaskApproval>> waiting() async =>
      (await _api.fetchWaitingApprovals())
          .map((e) => TaskApproval.fromJson(e as Map<String, dynamic>))
          .toList();

  @override
  Future<TaskApproval> get(int taskId, String date) async =>
      TaskApproval.fromJson(await _api.fetchApproval(taskId, date));

  @override
  Future<void> decide(int taskId, String date, bool approve) =>
      _api.decideApproval(taskId, date, approve);
}

final approvalApiProvider = Provider<ApprovalApi>((ref) => _HttpApprovalApi());

/// Occurrences waiting for the user's approval, for the bar in the Taken tab
/// (REQ-MOB-062). Keeps the last list when a refresh fails.
class WaitingApprovalsNotifier extends Notifier<List<TaskApproval>> {
  @override
  List<TaskApproval> build() => const [];

  Future<void> refresh() async {
    try {
      state = await ref.read(approvalApiProvider).waiting();
    } catch (err) {
      if (isAuthError(err)) {
        ref.read(authProvider.notifier).handleSessionExpired();
      }
    }
  }

  void remove(int taskId, String dateIso) {
    state = state
        .where((a) => !(a.taskId == taskId && a.dateIso == dateIso))
        .toList();
  }
}

final waitingApprovalsProvider =
    NotifierProvider<WaitingApprovalsNotifier, List<TaskApproval>>(
        WaitingApprovalsNotifier.new);

/// 'N taken wachten op bevestiging', or null without waiting approvals.
String? waitingBarText(int count) {
  if (count <= 0) return null;
  return count == 1
      ? '1 taak wacht op bevestiging'
      : '$count taken wachten op bevestiging';
}

/// What the approval screen shows (REQ-MOB-061).
class ApprovalScreenState {
  final TaskApproval? approval;
  final bool isLoading;
  final bool isDeciding;
  final String? error;

  /// 'Taak bevestigd' / 'Taak afgewezen' after a decision here.
  final String? done;

  const ApprovalScreenState({
    this.approval,
    this.isLoading = false,
    this.isDeciding = false,
    this.error,
    this.done,
  });

  /// The buttons only show while it still waits and nobody decided.
  bool get showButtons =>
      approval != null && approval!.isWaiting && done == null && error == null;
}

class ApprovalScreenController {
  final ApprovalApi api;
  final WaitingApprovalsNotifier waitingList;

  ApprovalScreenController(this.api, this.waitingList);

  Future<ApprovalScreenState> load(int taskId, String date) async {
    try {
      return ApprovalScreenState(approval: await api.get(taskId, date));
    } catch (err) {
      return ApprovalScreenState(error: friendlyErrorMessage(err));
    }
  }

  /// Approves or rejects; someone else's earlier decision comes back as the
  /// backend's message, which the screen then shows instead of the buttons.
  Future<ApprovalScreenState> decide(
      ApprovalScreenState current, bool approve) async {
    final approval = current.approval!;
    try {
      await api.decide(approval.taskId, approval.dateIso, approve);
      waitingList.remove(approval.taskId, approval.dateIso);
      return ApprovalScreenState(
        approval: approval,
        done: approve ? 'Taak bevestigd' : 'Taak afgewezen',
      );
    } on DioException catch (err) {
      if (err.response?.statusCode == 409) {
        waitingList.remove(approval.taskId, approval.dateIso);
        final updated = await load(approval.taskId, approval.dateIso);
        return updated.approval != null
            ? updated
            : ApprovalScreenState(
                approval: approval, error: friendlyErrorMessage(err));
      }
      return ApprovalScreenState(
          approval: approval, error: friendlyErrorMessage(err));
    } catch (err) {
      return ApprovalScreenState(
          approval: approval, error: friendlyErrorMessage(err));
    }
  }
}

final approvalScreenControllerProvider = Provider<ApprovalScreenController>(
  (ref) => ApprovalScreenController(
    ref.read(approvalApiProvider),
    ref.read(waitingApprovalsProvider.notifier),
  ),
);

/// Asks MainScreen to show a tab, e.g. after tapping a notification.
class MainTabRequest extends Notifier<int?> {
  @override
  int? build() => null;

  void show(int index) => state = index;

  void handled() => state = null;
}

final mainTabRequestProvider =
    NotifierProvider<MainTabRequest, int?>(MainTabRequest.new);

const tasksTabIndex = 1;
