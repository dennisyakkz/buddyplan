// Task guidance on the phone (REQ-MOB-080, REQ-MOB-081): the models of
// /api/guidance and the rules of the 'now' screen, without Flutter widgets, so
// they can be tested directly.

class GuidanceStep {
  final int id;
  final String text;
  final String? icon;
  final String? photoUrl;
  final int? timerSeconds;

  const GuidanceStep(
      {required this.id,
      required this.text,
      this.icon,
      this.photoUrl,
      this.timerSeconds});

  factory GuidanceStep.fromJson(Map<String, dynamic> j) => GuidanceStep(
        id: j['id'] as int,
        text: (j['text'] ?? '') as String,
        icon: j['icon'] as String?,
        photoUrl: j['photo_url'] as String?,
        timerSeconds: j['timer_seconds'] as int?,
      );
}

class Occurrence {
  final int taskId;
  final String? date;
  final String title;
  final String? icon;
  final String? state;
  final String? stepMode;
  final List<GuidanceStep> steps;
  final int? currentStep;
  final DateTime? stepStartedAt;
  final DateTime? dueAt;
  final DateTime? deadline;
  final bool laterAllowed;
  final int laterMinutes;
  final bool asking;
  final String? cant;
  final String? helper;

  const Occurrence({
    required this.taskId,
    this.date,
    required this.title,
    this.icon,
    this.state,
    this.stepMode,
    this.steps = const [],
    this.currentStep,
    this.stepStartedAt,
    this.dueAt,
    this.deadline,
    this.laterAllowed = false,
    this.laterMinutes = 0,
    this.asking = false,
    this.cant,
    this.helper,
  });

  factory Occurrence.fromJson(Map<String, dynamic> j) => Occurrence(
        taskId: j['task_id'] as int,
        date: j['date'] as String?,
        title: (j['title'] ?? '') as String,
        icon: j['icon'] as String?,
        state: j['state'] as String?,
        stepMode: j['step_mode'] as String?,
        steps: [
          for (final s in (j['steps'] as List? ?? const []))
            GuidanceStep.fromJson(s as Map<String, dynamic>)
        ],
        currentStep: j['current_step'] as int?,
        stepStartedAt: _time(j['step_started_at']),
        dueAt: _time(j['due_at']),
        deadline: _time(j['deadline']),
        laterAllowed: (j['later_allowed'] ?? false) as bool,
        laterMinutes: (j['later_minutes'] ?? 0) as int,
        asking: (j['asking'] ?? false) as bool,
        cant: j['cant'] as String?,
        helper: j['helper'] as String?,
      );

  bool get inSteps =>
      state == 'started' &&
      stepMode == 'steps' &&
      currentStep != null &&
      currentStep! < steps.length;
}

DateTime? _time(Object? v) => v is String ? DateTime.tryParse(v) : null;

class GuidancePerson {
  final int personId;
  final String name;
  final Occurrence? now;
  final Occurrence? next;
  final List<Occurrence> choices;
  final List<Occurrence> coming;
  final bool showNext;
  final String chooser;
  final String tone;
  final int signal;

  const GuidancePerson({
    required this.personId,
    required this.name,
    this.now,
    this.next,
    this.choices = const [],
    this.coming = const [],
    this.showNext = false,
    this.chooser = 'system',
    this.tone = 'rustig',
    this.signal = 0,
  });

  factory GuidancePerson.fromJson(Map<String, dynamic> j) {
    final s = (j['settings'] as Map<String, dynamic>?) ?? const {};
    List<Occurrence> list(String key) => [
          for (final o in (j[key] as List? ?? const []))
            Occurrence.fromJson(o as Map<String, dynamic>)
        ];
    return GuidancePerson(
      personId: j['person_id'] as int,
      name: (j['name'] ?? '') as String,
      now: j['now'] == null
          ? null
          : Occurrence.fromJson(j['now'] as Map<String, dynamic>),
      next: j['next'] == null
          ? null
          : Occurrence.fromJson(j['next'] as Map<String, dynamic>),
      choices: list('choices'),
      coming: list('coming'),
      showNext: (s['show_next'] ?? false) as bool,
      chooser: (s['chooser'] ?? 'system') as String,
      tone: (s['tone'] ?? 'rustig') as String,
      signal: (j['signal'] ?? 0) as int,
    );
  }

  bool get hasSomething =>
      now != null || choices.isNotEmpty || coming.isNotEmpty;
}

class GuidanceView {
  final String revision;
  final int? me;
  final List<GuidancePerson> persons;

  const GuidanceView({this.revision = '', this.me, this.persons = const []});

  factory GuidanceView.fromJson(Map<String, dynamic> j) => GuidanceView(
        revision: (j['revision'] ?? '') as String,
        me: j['me'] as int?,
        persons: [
          for (final p in (j['persons'] as List? ?? const []))
            GuidancePerson.fromJson(p as Map<String, dynamic>)
        ],
      );

  /// REQ-MOB-080: the logged-in person's own 'now', choices or helper.
  GuidancePerson? get mine {
    for (final p in persons) {
      if (p.personId == me && p.hasSomething) return p;
    }
    return null;
  }
}

/// What the 'now' screen shows.
enum NowScreen {
  main,
  steps,
  explanation,
  areYou,
  helpAsk,
  caregiver,
  coming,
  choices,
  compliment,
  nothing,
}

class NowButton {
  final String action; // the server's action; 'step' is 'Klaar' on a step
  final String label;
  final bool primary;
  const NowButton(this.action, this.label, {this.primary = false});

  @override
  String toString() => label;
}

NowScreen nowScreen(GuidancePerson? p,
    {bool asked = false, bool praising = false}) {
  if (praising) return NowScreen.compliment;
  if (p == null) return NowScreen.nothing;
  final o = p.now;
  if (o == null) {
    if (p.choices.isNotEmpty) return NowScreen.choices;
    if (p.coming.isNotEmpty) return NowScreen.coming;
    return NowScreen.nothing;
  }
  if (o.cant == 'offered' || asked) return NowScreen.helpAsk;
  if (o.cant == 'waiting') return NowScreen.caregiver;
  if (o.inSteps) return NowScreen.steps;
  if (o.asking) return NowScreen.areYou;
  if (o.stepMode == 'explain') return NowScreen.explanation;
  return NowScreen.main;
}

/// REQ-DSH-060 .. 062 as on the dashboard. The phone has the AI buddy's chat,
/// but help goes through the steps, or to the caregiver without steps.
List<NowButton> nowButtons(NowScreen screen, Occurrence? o) {
  switch (screen) {
    case NowScreen.main:
    case NowScreen.explanation:
      final withSteps = screen == NowScreen.main &&
          o != null &&
          o.stepMode == 'steps' &&
          o.steps.isNotEmpty;
      return [
        withSteps
            ? const NowButton('start', 'Start', primary: true)
            : const NowButton('done', 'Klaar', primary: true),
        if (o?.laterAllowed ?? false) const NowButton('later', 'Later'),
        const NowButton('cant', 'Lukt niet'),
      ];
    case NowScreen.steps:
      return const [NowButton('step', 'Klaar', primary: true)];
    case NowScreen.areYou:
      return const [
        NowButton('busy', 'Ja, ik ben bezig'),
        NowButton('done', 'Klaar', primary: true),
        NowButton('cant', 'Lukt niet'),
      ];
    case NowScreen.helpAsk:
      return const [
        NowButton('help', 'Ja', primary: true),
        NowButton('decline', 'Nee'),
      ];
    case NowScreen.caregiver:
      return const [NowButton('done', 'Klaar', primary: true)];
    default:
      return const [];
  }
}

/// REQ-DSH-063: the compliment in the profile's tone.
String compliment(String tone, String name) {
  switch (tone) {
    case 'direct':
      return 'Top, klaar!';
    case 'speels':
      return 'Joepie, $name! Weer een ster erbij!';
    default:
      return 'Goed gedaan, $name!';
  }
}

/// Seconds left of the current step's timer, or null without one.
int? timerLeft(Occurrence o, DateTime now) {
  final i = o.currentStep;
  if (i == null || i >= o.steps.length) return null;
  final seconds = o.steps[i].timerSeconds;
  final started = o.stepStartedAt;
  if (seconds == null || started == null) return null;
  final left =
      started.add(Duration(seconds: seconds)).difference(now).inSeconds;
  return left < 0 ? 0 : left;
}

/// How far the time from due to deadline has gone, 0..1.
double? timeBar(Occurrence o, DateTime now) {
  final due = o.dueAt, end = o.deadline;
  if (due == null || end == null || !end.isAfter(due)) return null;
  final f = now.difference(due).inSeconds / end.difference(due).inSeconds;
  return f.clamp(0.0, 1.0);
}

String laterText(int minutes) => 'Over $minutes minuten weer';
String comingText(String? helper) => '${helper ?? 'Je begeleider'} komt helpen';
const caregiverText = 'Je begeleider krijgt een bericht';
const helpAskText = 'Zal ik je helpen?';
const areYouText = 'Lukt het?';
const pickText = 'Wat ga je nu doen?';

// --- caregiver alerts (REQ-MOB-081) ----------------------------------------

class GuidanceAlert {
  final int id;
  final String kind; // cant | not_done
  final String title;
  final String body;
  final String? answer;
  final String? answeredBy;

  const GuidanceAlert({
    required this.id,
    required this.kind,
    required this.title,
    required this.body,
    this.answer,
    this.answeredBy,
  });

  factory GuidanceAlert.fromJson(Map<String, dynamic> j) => GuidanceAlert(
        id: j['id'] as int,
        kind: (j['kind'] ?? '') as String,
        title: (j['title'] ?? '') as String,
        body: (j['body'] ?? '') as String,
        answer: j['answer'] as String?,
        answeredBy: j['answered_by'] as String?,
      );

  /// Someone answered first: '<naam> heeft dit al opgepakt', without answers.
  String? get handledText => answer == null
      ? null
      : '${answeredBy ?? 'Iemand anders'} heeft dit al opgepakt';

  /// The answers of REQ-BE-182, for 'Lukt niet' and 'nog niet gedaan' alike.
  List<({String answer, String label})> get answers => handledText != null
      ? const []
      : const [
          (answer: 'later', label: 'Later opnieuw'),
          (answer: 'skip', label: 'Vervalt vandaag'),
          (answer: 'coming', label: 'Ik kom helpen'),
        ];
}

/// The default time for 'Later opnieuw': one hour from now, as 'HH:MM'.
String defaultAgainTime(DateTime now) {
  final t = now.add(const Duration(hours: 1));
  String two(int v) => v.toString().padLeft(2, '0');
  return '${two(t.hour)}:${two(t.minute)}';
}
