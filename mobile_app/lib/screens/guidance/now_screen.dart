import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../guidance/guidance.dart';
import '../../providers/guidance_provider.dart';
import '../../ui/material_task_icon.dart';

/// REQ-MOB-080: the user's 'now' on top of the task view; a tap opens the
/// 'now' screen.
class NowCard extends ConsumerWidget {
  const NowCard({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final p = ref.watch(guidanceProvider).mine;
    if (p == null) return const SizedBox.shrink();
    final scheme = Theme.of(context).colorScheme;
    final o = p.now;
    final title = o?.title ??
        (p.choices.isNotEmpty ? pickText : comingText(p.coming.first.helper));
    final bar = o == null ? null : timeBar(o, DateTime.now());
    return Card(
      key: const Key('now-card'),
      margin: const EdgeInsets.fromLTRB(12, 8, 12, 4),
      color: scheme.primaryContainer,
      child: InkWell(
        onTap: p.coming.isNotEmpty && o == null
            ? null
            : () => openNowScreen(context),
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Nu', style: TextStyle(color: scheme.onPrimaryContainer)),
              const SizedBox(height: 4),
              Row(children: [
                if (o != null) ...[
                  MaterialTaskIcon(
                      iconId: o.icon,
                      size: 32,
                      color: scheme.onPrimaryContainer),
                  const SizedBox(width: 12),
                ],
                Expanded(
                  child: Text(title,
                      style: TextStyle(
                          fontSize: 20,
                          fontWeight: FontWeight.bold,
                          color: scheme.onPrimaryContainer)),
                ),
              ]),
              if (bar != null) ...[
                const SizedBox(height: 8),
                LinearProgressIndicator(value: bar),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

void openNowScreen(BuildContext context) {
  Navigator.of(context)
      .push(MaterialPageRoute(builder: (_) => const NowScreenPage()));
}

/// The full 'now' screen, as on the dashboard (REQ-DSH-060 .. 063).
class NowScreenPage extends ConsumerStatefulWidget {
  const NowScreenPage({super.key});

  @override
  ConsumerState<NowScreenPage> createState() => _NowScreenPageState();
}

class _NowScreenPageState extends ConsumerState<NowScreenPage> {
  Timer? _tick;
  Timer? _poll;
  final _fired = <String>{};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback(
        (_) => ref.read(guidanceProvider.notifier).refresh());
    _poll = Timer.periodic(const Duration(seconds: 5),
        (_) => ref.read(guidanceProvider.notifier).refresh());
    _tick = Timer.periodic(const Duration(seconds: 1), (_) => _onTick());
  }

  @override
  void dispose() {
    _tick?.cancel();
    _poll?.cancel();
    super.dispose();
  }

  void _onTick() {
    if (!mounted) return;
    final o = ref.read(guidanceProvider).mine?.now;
    if (o != null && o.inSteps) {
      final left = timerLeft(o, DateTime.now());
      final key = '${o.taskId}:${o.date}:${o.currentStep}';
      if (left == 0 && _fired.add(key)) {
        ref.read(guidanceProvider.notifier).act('step');
      }
      setState(() {}); // the countdown
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(guidanceProvider);
    ref.listen(guidanceProvider.select((s) => s.praise), (_, praise) {
      if (praise != null) {
        Future<void>.delayed(const Duration(seconds: 2), () {
          ref.read(guidanceProvider.notifier).endPraise();
        });
      }
    });
    ref.listen(guidanceProvider.select((s) => s.message), (_, message) {
      if (message != null) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(message)));
        ref.read(guidanceProvider.notifier).clearMessage();
      }
    });
    final p = state.mine;
    final screen = state.screen;
    final o = p?.now;
    return Scaffold(
      appBar: AppBar(title: Text(p?.name ?? 'Nu')),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            children: [
              Expanded(child: Center(child: _body(screen, state, p, o))),
              for (final b in nowButtons(screen, o))
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: SizedBox(
                    width: double.infinity,
                    height: 60,
                    child: b.primary
                        ? FilledButton(
                            key: Key('now-${b.action}'),
                            onPressed: state.busy
                                ? null
                                : () => ref
                                    .read(guidanceProvider.notifier)
                                    .act(b.action),
                            child: Text(b.label,
                                style: const TextStyle(fontSize: 20)))
                        : OutlinedButton(
                            key: Key('now-${b.action}'),
                            onPressed: state.busy
                                ? null
                                : () => ref
                                    .read(guidanceProvider.notifier)
                                    .act(b.action),
                            child: Text(b.label,
                                style: const TextStyle(fontSize: 20))),
                  ),
                ),
              if (p != null &&
                  p.showNext &&
                  p.next != null &&
                  screen != NowScreen.compliment)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Text('Daarna: ${p.next!.title}'),
                ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _body(
      NowScreen screen, GuidanceState state, GuidancePerson? p, Occurrence? o) {
    const big = TextStyle(fontSize: 30, fontWeight: FontWeight.bold);
    switch (screen) {
      case NowScreen.compliment:
        return Column(mainAxisSize: MainAxisSize.min, children: [
          const Icon(Icons.star, size: 96, color: Color(0xFFD8745E)),
          Text(state.praise!, style: big, textAlign: TextAlign.center),
        ]);
      case NowScreen.nothing:
        return const Text('Er is nu niets te doen.');
      case NowScreen.coming:
        return Text(comingText(p!.coming.first.helper),
            style: big, textAlign: TextAlign.center);
      case NowScreen.choices:
        return Column(mainAxisSize: MainAxisSize.min, children: [
          const Text(pickText, style: big),
          const SizedBox(height: 16),
          for (final c in p!.choices.take(3))
            Card(
              child: ListTile(
                leading: MaterialTaskIcon(iconId: c.icon, size: 36),
                title: Text(c.title, style: const TextStyle(fontSize: 20)),
                onTap: () =>
                    ref.read(guidanceProvider.notifier).act('pick', on: c),
              ),
            ),
        ]);
      case NowScreen.steps:
        final i = o!.currentStep!;
        final s = o.steps[i];
        final left = timerLeft(o, DateTime.now());
        return Column(mainAxisSize: MainAxisSize.min, children: [
          Text('Stap ${i + 1} van ${o.steps.length}'),
          if (left != null)
            Text('${left ~/ 60}:${(left % 60).toString().padLeft(2, '0')}',
                style:
                    const TextStyle(fontSize: 28, fontWeight: FontWeight.bold)),
          const SizedBox(height: 16),
          MaterialTaskIcon(iconId: s.icon, size: 110),
          const SizedBox(height: 16),
          Text(s.text, style: big, textAlign: TextAlign.center),
        ]);
      case NowScreen.explanation:
        return ListView(children: [
          Text(o!.title, style: big, textAlign: TextAlign.center),
          for (var i = 0; i < o.steps.length; i++)
            ListTile(
              leading: MaterialTaskIcon(iconId: o.steps[i].icon, size: 32),
              title: Text('${i + 1}. ${o.steps[i].text}',
                  style: const TextStyle(fontSize: 20)),
            ),
        ]);
      case NowScreen.main:
        final bar = timeBar(o!, DateTime.now());
        return Column(mainAxisSize: MainAxisSize.min, children: [
          MaterialTaskIcon(iconId: o.icon, size: 110),
          const SizedBox(height: 16),
          Text(o.title, style: big, textAlign: TextAlign.center),
          if (bar != null)
            Padding(
                padding: const EdgeInsets.only(top: 16),
                child: LinearProgressIndicator(value: bar)),
        ]);
      case NowScreen.areYou:
      case NowScreen.helpAsk:
      case NowScreen.caregiver:
        final text = screen == NowScreen.areYou
            ? areYouText
            : screen == NowScreen.helpAsk
                ? helpAskText
                : caregiverText;
        return Column(mainAxisSize: MainAxisSize.min, children: [
          Text(o!.title, style: const TextStyle(fontSize: 22)),
          const SizedBox(height: 24),
          Text(text, style: big, textAlign: TextAlign.center),
        ]);
    }
  }
}
