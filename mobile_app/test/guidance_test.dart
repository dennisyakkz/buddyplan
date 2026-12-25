// REQ-MOB-080, REQ-MOB-081: the user's 'now' and the caregiver's answers.
// The backend is replaced by a fake; the screens are pumped on their own.
import 'package:buddyplan_mobile/core/push_service.dart';
import 'package:buddyplan_mobile/guidance/guidance.dart';
import 'package:buddyplan_mobile/guidance/guidance_api.dart';
import 'package:buddyplan_mobile/providers/guidance_provider.dart';
import 'package:buddyplan_mobile/providers/push_provider.dart';
import 'package:buddyplan_mobile/screens/guidance/alert_screen.dart';
import 'package:buddyplan_mobile/screens/guidance/now_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> occ(int id, String title,
        {String? mode,
        List<String> steps = const [],
        String state = 'due',
        int? step,
        bool later = true,
        bool asking = false,
        String? cant}) =>
    {
      'task_id': id,
      'date': '2026-12-25',
      'title': title,
      'icon': 'md:check_circle',
      'state': state,
      'step_mode': mode,
      'steps': [
        for (var i = 0; i < steps.length; i++)
          {'id': 100 + i, 'text': steps[i], 'icon': null, 'photo_url': null}
      ],
      'current_step': step,
      'later_allowed': later,
      'later_minutes': 10,
      'asking': asking,
      'cant': cant,
    };

Map<String, dynamic> view(int me, List<Map<String, dynamic>> persons,
        {String rev = 'r1'}) =>
    {'revision': rev, 'me': me, 'persons': persons};

Map<String, dynamic> person(int id, String name, Map<String, dynamic>? now,
        {String tone = 'rustig'}) =>
    {
      'person_id': id,
      'name': name,
      'now': now,
      'choices': [],
      'coming': [],
      'settings': {'tone': tone, 'show_next': false},
      'signal': 1,
    };

class FakeGuidanceApi implements GuidanceApi {
  Map<String, dynamic> body = view(1, []);
  final acts = <String>[];
  final answers = <String>[];
  Map<String, Map<String, dynamic>> results = {};
  GuidanceAlert alertBody = const GuidanceAlert(
      id: 5,
      kind: 'cant',
      title: 'Taak lukt niet',
      body: 'Sam geeft aan dat Douchen niet lukt');
  String? takenBy;
  int openedCount = 0;

  @override
  Future<GuidanceView> fetch() async => GuidanceView.fromJson(body);

  @override
  Future<Map<String, dynamic>> act(
      int taskId, String action, String? date) async {
    acts.add('$taskId/$action');
    return results['$taskId/$action'] ?? {'status': 'ok'};
  }

  @override
  Future<GuidanceAlert> alert(int id) async => alertBody;

  @override
  Future<void> opened(int id) async => openedCount++;

  @override
  Future<void> answer(int id, String answer, {String? time}) async {
    if (takenBy != null) {
      alertBody = GuidanceAlert(
          id: id,
          kind: alertBody.kind,
          title: alertBody.title,
          body: alertBody.body,
          answer: 'coming',
          answeredBy: takenBy);
      throw AlertTakenException('Al afgehandeld door $takenBy');
    }
    answers.add(time == null ? answer : '$answer@$time');
  }
}

Widget app(FakeGuidanceApi api, Widget home) => ProviderScope(
      overrides: [guidanceApiProvider.overrideWithValue(api)],
      child: MaterialApp(home: home),
    );

void main() {
  test('now at top', () async {
    final api = FakeGuidanceApi()
      ..body = view(1, [
        person(2, 'Noor', occ(9, 'Ontbijten')), // a managed person: not on top
        person(1, 'Sam', occ(7, 'Tanden poetsen')),
      ]);
    final c = ProviderContainer(
        overrides: [guidanceApiProvider.overrideWithValue(api)]);
    addTearDown(c.dispose);
    await c.read(guidanceProvider.notifier).refresh();
    final s = c.read(guidanceProvider);
    expect(s.mine?.name, 'Sam');
    expect(s.mine?.now?.title, 'Tanden poetsen');
    expect(s.screen, NowScreen.main);
    expect(nowButtons(s.screen, s.mine!.now).map((b) => b.label),
        ['Klaar', 'Later', 'Lukt niet']);

    // 'Lukt niet' asks for help; 'Nee' tells the caregiver.
    await c.read(guidanceProvider.notifier).act('cant');
    expect(c.read(guidanceProvider).screen, NowScreen.helpAsk);
    await c.read(guidanceProvider.notifier).act('decline');
    expect(c.read(guidanceProvider).message, caregiverText);

    // Done: the compliment in the profile's tone.
    api.results['7/done'] = {'status': 'done'};
    await c.read(guidanceProvider.notifier).act('done');
    expect(c.read(guidanceProvider).praise, 'Goed gedaan, Sam!');
    expect(api.acts, ['7/cant', '7/decline', '7/done']);

    // Steps: one at a time with 'Stap n van m'.
    api.body = view(
        1,
        [
          person(
              1,
              'Sam',
              occ(8, 'Douchen',
                  mode: 'steps',
                  steps: ['Kraan open', 'Wassen'],
                  state: 'started',
                  step: 1))
        ],
        rev: 'r2');
    c.read(guidanceProvider.notifier).endPraise();
    await c.read(guidanceProvider.notifier).refresh();
    expect(c.read(guidanceProvider).screen, NowScreen.steps);

    // Nobody to show: no card.
    api.body = view(1, [person(1, 'Sam', null)], rev: 'r3');
    await c.read(guidanceProvider.notifier).refresh();
    expect(c.read(guidanceProvider).mine, isNull);
  });

  testWidgets('now card opens the now screen', (tester) async {
    final api = FakeGuidanceApi()
      ..body = view(1, [person(1, 'Sam', occ(7, 'Tanden poetsen'))]);
    await tester.pumpWidget(
        app(api, Scaffold(body: Consumer(builder: (context, ref, _) {
      ref.read(guidanceProvider.notifier).refresh();
      return const NowCard();
    }))));
    await tester.pumpAndSettle();
    expect(find.text('Tanden poetsen'), findsOneWidget);
    await tester.tap(find.byKey(const Key('now-card')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byKey(const Key('now-later')), findsOneWidget);
    await tester.tap(find.byKey(const Key('now-later')));
    await tester.pump();
    await tester.pump();
    expect(api.acts, ['7/later']);
    expect(find.text('Over 10 minuten weer'), findsOneWidget);
    await tester.pumpWidget(const SizedBox()); // stops the screen's timers
  });

  test('push opens now screen', () {
    final now = PushTap.fromData({
      'type': 'guidance',
      'task_id': '7',
      'date': '2026-12-25',
      'kind': 'now'
    });
    expect(screenForTap(now!), isA<NowScreenPage>());
    final alert = PushTap.fromData(
        {'type': 'guidance_alert', 'alert_id': '5', 'kind': 'cant'});
    expect(screenForTap(alert!),
        isA<AlertScreen>().having((s) => s.alertId, 'alertId', 5));
    expect(
        screenForTap(PushTap.fromData(
            {'type': 'guidance_alert_done', 'alert_id': '5'})!),
        isA<AlertScreen>());
    expect(
        screenForTap(const PushTap('task_decided', 7, '2026-12-25')), isNull);
  });

  testWidgets('cant answers', (tester) async {
    final api = FakeGuidanceApi();
    await tester.pumpWidget(app(api, const AlertScreen(alertId: 5)));
    await tester.pumpAndSettle();
    expect(find.text('Sam geeft aan dat Douchen niet lukt'), findsOneWidget);
    expect(find.textContaining('Later opnieuw om'), findsOneWidget);
    expect(find.text('Vervalt vandaag'), findsOneWidget);
    expect(find.text('Ik kom helpen'), findsOneWidget);
    expect(api.openedCount, 1);
    await tester.tap(find.byKey(const Key('alert-later')));
    await tester.pumpAndSettle();
    expect(api.answers.single, startsWith('later@'));
    expect(find.text('Verstuurd'), findsOneWidget);
    expect(defaultAgainTime(DateTime(2026, 12, 25, 9, 30)), '10:30');
  });

  testWidgets('already handled', (tester) async {
    final api = FakeGuidanceApi()..takenBy = 'Begeleider';
    await tester.pumpWidget(app(api, const AlertScreen(alertId: 5)));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('alert-coming')));
    await tester.pumpAndSettle();
    expect(find.text('Begeleider heeft dit al opgepakt'), findsOneWidget);
    expect(find.text('Ik kom helpen'), findsNothing);
    expect(api.answers, isEmpty);
  });
}
