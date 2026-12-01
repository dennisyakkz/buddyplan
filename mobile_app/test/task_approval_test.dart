// REQ-MOB-021, REQ-MOB-060..062: completing with approval, notifications and
// the approval screen. Firebase and the backend are replaced by fakes.
import 'dart:async';

import 'package:buddyplan_mobile/core/push_service.dart';
import 'package:buddyplan_mobile/models/task_item.dart';
import 'package:buddyplan_mobile/providers/approval_provider.dart';
import 'package:buddyplan_mobile/widgets/complete_task_dialog.dart';
import 'package:buddyplan_mobile/widgets/task_tile.dart';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

TaskItem task({bool needsApproval = false, bool waiting = false}) => TaskItem(
      id: '7',
      title: 'Tafel dekken',
      description: '',
      icon: 'md:check_circle',
      personId: 3,
      date: DateTime(2026, 12, 1),
      completed: false,
      waitingForApproval: waiting,
      needsApproval: needsApproval,
    );

// --- fakes for notifications ---------------------------------------------------

class FakePlatform implements PushPlatform {
  bool startFails = false;
  bool permission = true;
  String? currentToken = 'token-1';
  final started = <FirebaseClientValues?>[];
  bool deleted = false;
  final refresh = StreamController<String>.broadcast();
  final tapController = StreamController<PushTap>.broadcast();
  final foregroundController =
      StreamController<({String title, String body, PushTap? tap})>.broadcast();
  PushTap? initial;

  @override
  Future<bool> start(FirebaseClientValues? values) async {
    if (startFails) throw Exception('no firebase');
    started.add(values);
    return true;
  }

  @override
  Future<bool> requestPermission() async => permission;

  @override
  Future<String?> token() async => currentToken;

  @override
  Stream<String> get tokenRefresh => refresh.stream;

  @override
  Future<void> deleteToken() async => deleted = true;

  @override
  Future<PushTap?> initialTap() async => initial;

  @override
  Stream<PushTap> get taps => tapController.stream;

  @override
  Stream<({String title, String body, PushTap? tap})> get foreground =>
      foregroundController.stream;
}

class FakePushApi implements PushApi {
  Map<String, dynamic> answer = {
    'available': true,
    'project_id': 'gezin-project',
    'app_id': '1:1:android:a',
    'api_key': 'AIza',
    'sender_id': '1',
  };
  final registered = <String>[];
  int unregistered = 0;

  @override
  Future<Map<String, dynamic>> config() async => answer;

  @override
  Future<void> register(String token) async => registered.add(token);

  @override
  Future<void> unregister() async => unregistered++;
}

class MemoryStore implements PushStore {
  String? value;

  @override
  String? read() => value;

  @override
  Future<void> write(String? v) async => value = v;
}

// --- fakes for approval ----------------------------------------------------------

class FakeApprovalApi implements ApprovalApi {
  final decisions = <bool>[];
  bool alreadyDecided = false;
  String status = 'waiting';

  TaskApproval approval({String? message}) => TaskApproval(
        taskId: 7,
        title: 'Tafel dekken',
        icon: 'default',
        personName: 'Sam',
        date: DateTime(2026, 12, 1),
        reportedAt: DateTime(2026, 12, 1, 17, 5),
        status: status,
        message: message,
      );

  @override
  Future<List<TaskApproval>> waiting() async => [approval()];

  @override
  Future<TaskApproval> get(int taskId, String date) async => approval(
      message:
          status == 'waiting' ? null : 'Deze taak is al bevestigd door Mama');

  @override
  Future<void> decide(int taskId, String date, bool approve) async {
    if (alreadyDecided) {
      status = 'approved';
      throw DioException(
        requestOptions: RequestOptions(path: '/api/tasks/7/approval'),
        response: Response(
          requestOptions: RequestOptions(path: '/api/tasks/7/approval'),
          statusCode: 409,
          data: {'detail': 'Deze taak is al bevestigd door Mama'},
        ),
        type: DioExceptionType.badResponse,
      );
    }
    decisions.add(approve);
  }
}

void main() {
  group('Complete tasks (REQ-MOB-021)', () {
    testWidgets('completing asks for confirmation', (tester) async {
      bool? result;
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () async =>
                result = await confirmCompleteTask(context, task()),
            child: const Text('afvinken'),
          ),
        ),
      ));
      await tester.tap(find.text('afvinken'));
      await tester.pumpAndSettle();
      expect(find.text('Taak afmelden?'), findsOneWidget);
      await tester.tap(find.text('Annuleren'));
      await tester.pumpAndSettle();
      expect(result, isFalse);

      await tester.tap(find.text('afvinken'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Afmelden'));
      await tester.pumpAndSettle();
      expect(result, isTrue);
    });

    testWidgets('a task needing approval shows the waiting state',
        (tester) async {
      final reported = completedOptimistically(task(needsApproval: true));
      expect(reported.waitingForApproval, isTrue);
      expect(reported.completed, isFalse);
      expect(reported.isReported, isTrue);
      expect(completedOptimistically(task()).completed, isTrue);

      var completeTaps = 0;
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: TaskTile(task: reported, onComplete: () => completeTaps++),
        ),
      ));
      expect(find.text('Wacht op bevestiging'), findsOneWidget);
      expect(find.byIcon(Icons.hourglass_top), findsWidgets);
      expect(find.byTooltip('Markeer als gedaan'), findsNothing);
    });

    test('offline uses the last known setting', () {
      // The setting travels with the cached task, so it is known offline.
      final fromServer = TaskItem.fromJson({
        'id': '7',
        'title': 'Tafel dekken',
        'date': '2026-12-01',
        'completed': false,
        'waiting_for_approval': false,
        'needs_approval': true,
      });
      final cached = TaskItem.fromJson(fromServer.toJson());
      expect(cached.needsApproval, isTrue);
      expect(completedOptimistically(cached).waitingForApproval, isTrue);
    });
  });

  group('Receive notifications (REQ-MOB-060)', () {
    late FakePlatform platform;
    late FakePushApi api;
    late MemoryStore store;
    late List<PushTap> taps;

    PushService service() => PushService(
          platform: platform,
          api: api,
          store: store,
          onTap: taps.add,
          onForeground: (_, __, ___) {},
        );

    setUp(() {
      platform = FakePlatform();
      api = FakePushApi();
      store = MemoryStore();
      taps = [];
    });

    test('client values are fetched and stored', () async {
      await service().connect();
      final stored = FirebaseClientValues.decode(store.value);
      expect(stored?.projectId, 'gezin-project');
      expect(platform.started.single?.projectId, 'gezin-project');

      // The next start uses the stored project, which the Android side started
      final next = FakePlatform();
      platform = next;
      final restarted = service();
      await restarted.startStored();
      expect(next.started, [null]);
      expect(restarted.isStarted, isTrue);
    });

    test('token is registered and refreshed', () async {
      await service().connect();
      expect(api.registered, ['token-1']);
      platform.refresh.add('token-2');
      await Future<void>.delayed(Duration.zero);
      expect(api.registered, ['token-1', 'token-2']);
    });

    test('logout unregisters and forgets', () async {
      final push = service();
      await push.connect();
      await push.disconnect();
      expect(api.unregistered, 1);
      expect(platform.deleted, isTrue);
      expect(store.value, isNull);
    });

    test('not available or no permission keeps working', () async {
      api.answer = {'available': false};
      store.value = 'oud';
      await service().connect();
      expect(store.value, isNull);
      expect(platform.started, isEmpty);
      expect(api.registered, isEmpty);

      api = FakePushApi();
      platform.permission = false;
      await service().connect();
      expect(api.registered, isEmpty);

      platform = FakePlatform()..startFails = true;
      api = FakePushApi();
      final push = service();
      await push.connect(); // no exception
      expect(push.isStarted, isFalse);
      expect(api.registered, isEmpty);
    });

    test('a tapped notification opens what it is about', () async {
      platform.initial = PushTap.fromData(
          {'type': 'task_approval', 'task_id': '7', 'date': '2026-12-01'});
      store.value = FirebaseClientValues.fromServer(api.answer)!.encode();
      await service().startStored();
      expect(taps.single.type, 'task_approval');
      expect(taps.single.taskId, 7);
      expect(taps.single.date, '2026-12-01');
    });
  });

  group('Approval screen and list (REQ-MOB-061, REQ-MOB-062)', () {
    late FakeApprovalApi api;
    late ProviderContainer container;

    setUp(() {
      api = FakeApprovalApi();
      container = ProviderContainer(
          overrides: [approvalApiProvider.overrideWithValue(api)]);
    });
    tearDown(() => container.dispose());

    test('approval screen approves and rejects', () async {
      final controller = container.read(approvalScreenControllerProvider);
      final loaded = await controller.load(7, '2026-12-01');
      expect(loaded.approval!.text, 'Sam heeft taak "Tafel dekken" uitgevoerd');
      expect(loaded.showButtons, isTrue);

      final approved = await controller.decide(loaded, true);
      expect(approved.done, 'Taak bevestigd');
      expect(approved.showButtons, isFalse);
      final rejected = await controller.decide(loaded, false);
      expect(rejected.done, 'Taak afgewezen');
      expect(api.decisions, [true, false]);
    });

    test('already handled shows the message', () async {
      final controller = container.read(approvalScreenControllerProvider);
      final loaded = await controller.load(7, '2026-12-01');
      api.alreadyDecided = true;
      final result = await controller.decide(loaded, false);
      expect(result.done, isNull);
      expect(result.showButtons, isFalse);
      expect(result.approval!.message, 'Deze taak is al bevestigd door Mama');
    });

    test('waiting bar counts and lists', () async {
      expect(waitingBarText(0), isNull);
      expect(waitingBarText(1), '1 taak wacht op bevestiging');
      expect(waitingBarText(3), '3 taken wachten op bevestiging');

      await container.read(waitingApprovalsProvider.notifier).refresh();
      expect(container.read(waitingApprovalsProvider).single.title,
          'Tafel dekken');
      final controller = container.read(approvalScreenControllerProvider);
      await controller.decide(await controller.load(7, '2026-12-01'), true);
      expect(container.read(waitingApprovalsProvider), isEmpty);
    });
  });
}
