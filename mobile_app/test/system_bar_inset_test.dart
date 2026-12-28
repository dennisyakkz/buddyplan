import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:buddyplan_mobile/ui/system_bar_inset.dart';

// REQ-MOB-071 / VER-MOB-071
const _bar = 48.0;

Widget _app({
  required Widget home,
  EdgeInsets bars = const EdgeInsets.only(top: 24, bottom: _bar),
  EdgeInsets keyboard = EdgeInsets.zero,
}) {
  return MediaQuery(
    data: MediaQueryData(
      size: const Size(400, 800),
      padding: EdgeInsets.fromLTRB(
        bars.left,
        bars.top,
        bars.right,
        (bars.bottom - keyboard.bottom).clamp(0, double.infinity),
      ),
      viewPadding: bars,
      viewInsets: keyboard,
    ),
    child: MaterialApp(
      builder: (context, child) => SystemBarInset(child: child!),
      home: home,
    ),
  );
}

Widget _screen() => Scaffold(
      body: Builder(
        builder: (context) => Column(
          children: [
            const Spacer(),
            Text(
              'bottom ${MediaQuery.of(context).padding.bottom}',
              key: const Key('padding'),
            ),
            FilledButton(
              key: const Key('button'),
              onPressed: () => showModalBottomSheet<void>(
                context: context,
                builder: (_) => Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    FilledButton(
                      key: const Key('save'),
                      onPressed: () {},
                      child: const Text('Opslaan'),
                    ),
                  ],
                ),
              ),
              child: const Text('Open'),
            ),
          ],
        ),
      ),
    );

void main() {
  testWidgets('screen stays above the navigation bar', (tester) async {
    tester.view.physicalSize = const Size(400, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_app(home: _screen()));
    expect(tester.getRect(find.byKey(const Key('button'))).bottom,
        lessThanOrEqualTo(800 - _bar));
    expect(find.text('bottom 0.0'), findsOneWidget);
  });

  testWidgets('sheet stays above the navigation bar', (tester) async {
    tester.view.physicalSize = const Size(400, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_app(home: _screen()));
    await tester.tap(find.byKey(const Key('button')));
    await tester.pumpAndSettle();
    expect(tester.getRect(find.byKey(const Key('save'))).bottom,
        lessThanOrEqualTo(800 - _bar));
  });

  testWidgets('side navigation bar in landscape', (tester) async {
    tester.view.physicalSize = const Size(400, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_app(
      home: _screen(),
      bars: const EdgeInsets.only(top: 24, right: _bar),
    ));
    expect(tester.getRect(find.byKey(const Key('button'))).right,
        lessThanOrEqualTo(400 - _bar));
  });

  testWidgets('no gap above the keyboard', (tester) async {
    tester.view.physicalSize = const Size(400, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_app(
      home: _screen(),
      keyboard: const EdgeInsets.only(bottom: 300),
    ));
    // the scaffold resizes for the keyboard only: the button ends right on it
    expect(tester.getRect(find.byKey(const Key('button'))).bottom,
        closeTo(800 - 300, 0.5));
  });
}
