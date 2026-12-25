import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../guidance/guidance.dart';
import '../guidance/guidance_api.dart';

final guidanceApiProvider = Provider<GuidanceApi>((ref) => HttpGuidanceApi());

class GuidanceState {
  final GuidanceView view;
  final bool asked; // 'Zal ik je helpen?' after 'Lukt niet' here
  final String? praise; // the compliment while it shows
  final String?
      message; // 'Over 10 minuten weer', 'Je begeleider krijgt een bericht'
  final bool busy;

  const GuidanceState({
    this.view = const GuidanceView(),
    this.asked = false,
    this.praise,
    this.message,
    this.busy = false,
  });

  GuidanceState copyWith({
    GuidanceView? view,
    bool? asked,
    String? praise,
    bool clearPraise = false,
    String? message,
    bool clearMessage = false,
    bool? busy,
  }) =>
      GuidanceState(
        view: view ?? this.view,
        asked: asked ?? this.asked,
        praise: clearPraise ? null : (praise ?? this.praise),
        message: clearMessage ? null : (message ?? this.message),
        busy: busy ?? this.busy,
      );

  GuidancePerson? get mine => view.mine;
  NowScreen get screen =>
      nowScreen(mine, asked: asked, praising: praise != null);
}

/// The user's own 'now' (REQ-MOB-080), asked for while the task view shows and
/// after each action.
class GuidanceNotifier extends Notifier<GuidanceState> {
  @override
  GuidanceState build() => const GuidanceState();

  GuidanceApi get _api => ref.read(guidanceApiProvider);

  Future<void> refresh() async {
    try {
      final view = await _api.fetch();
      if (view.revision.isNotEmpty && view.revision == state.view.revision) {
        return;
      }
      final mine = view.mine;
      final keepAsked = state.asked && mine?.now?.cant == null;
      state = state.copyWith(view: view, asked: keepAsked);
    } catch (_) {
      // offline: the last answer stays
    }
  }

  /// Carries out a button's action on the 'now' occurrence or a choice.
  Future<void> act(String action, {Occurrence? on}) async {
    final p = state.mine;
    final o = on ?? p?.now;
    if (p == null || o == null || state.busy) return;
    state = state.copyWith(busy: true, clearMessage: true);
    try {
      final result = await _api.act(o.taskId, action, o.date);
      final status = result['status'] as String?;
      if (status == 'done' || status == 'waiting') {
        state =
            state.copyWith(praise: compliment(p.tone, p.name), asked: false);
      } else if (action == 'later') {
        state = state.copyWith(
            message: laterText((result['minutes'] ?? o.laterMinutes) as int));
      } else if (action == 'cant') {
        state = state.copyWith(asked: true);
      } else if (action == 'decline') {
        state = state.copyWith(asked: false, message: caregiverText);
      } else if (action == 'help') {
        state = state.copyWith(asked: false, busy: false);
        // REQ-DSH-062: help goes through the steps, or to the caregiver
        await act(o.steps.isEmpty ? 'decline' : 'start', on: o);
        return;
      }
    } catch (_) {
      state = state.copyWith(message: 'Dat lukte niet, probeer het nog eens');
    } finally {
      state = state.copyWith(busy: false);
    }
    await refresh();
  }

  void endPraise() => state = state.copyWith(clearPraise: true);
  void clearMessage() => state = state.copyWith(clearMessage: true);
}

final guidanceProvider =
    NotifierProvider<GuidanceNotifier, GuidanceState>(GuidanceNotifier.new);
