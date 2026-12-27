import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../providers/ai_provider.dart';
import '../../providers/approval_provider.dart';
import '../../providers/guidance_provider.dart';
import '../guidance/now_screen.dart';
import 'approval_screen.dart';
import '../../widgets/complete_task_dialog.dart';
import '../../models/person.dart';
import '../../models/task_item.dart';
import '../../providers/tasks_provider.dart';
import '../../providers/task_users_provider.dart';
import '../../widgets/task_user_settings_row.dart';
import '../../widgets/outlook_refresh_indicator.dart';
import '../settings/settings_screen.dart';
import 'views/day_tasks_view.dart';
import 'views/week_tasks_view.dart';
import 'add_task_sheet.dart';
import '../../providers/role_provider.dart';
import '../../shopping/shopping_cache.dart';
import '../shopping/shopping_lists_screen.dart';
import '../shopping/shopping_task_screen.dart';
import '../shopping/task_planning.dart';
import 'task_detail_screen.dart';

enum TasksView { day, week }

class TasksScreen extends ConsumerStatefulWidget {
  const TasksScreen({super.key});

  @override
  ConsumerState<TasksScreen> createState() => _TasksScreenState();
}

class _TasksScreenState extends ConsumerState<TasksScreen>
    with WidgetsBindingObserver {
  TasksView _view = TasksView.day;
  DateTime _focusedDay = DateTime.now();
  Timer? _refreshTimer;
  Timer? _guidanceTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _refreshTimer = Timer.periodic(const Duration(minutes: 1), (_) {
      if (mounted) _refreshCurrentRange();
    });
    // REQ-MOB-080: the user's 'now' on top, kept fresh while the view shows
    _guidanceTimer = Timer.periodic(const Duration(seconds: 15), (_) {
      if (mounted) ref.read(guidanceProvider.notifier).refresh();
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _loadCurrentRange();
      ref.read(taskUsersProvider.notifier).load();
      ref.read(waitingApprovalsProvider.notifier).refresh();
      ref.read(guidanceProvider.notifier).refresh();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _refreshTimer?.cancel();
    _guidanceTimer?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && mounted) {
      Future<void>.delayed(const Duration(milliseconds: 600), () {
        if (mounted) _refreshCurrentRange();
      });
    }
  }

  void _loadCurrentRange() {
    final start = _view == TasksView.week ? _monday(_focusedDay) : _focusedDay;
    final end = _view == TasksView.week
        ? _monday(_focusedDay).add(const Duration(days: 6))
        : _focusedDay;
    ref.read(tasksProvider.notifier).loadRange(start, end);
  }

  Future<void> _refreshCurrentRange() async {
    final start = _view == TasksView.week ? _monday(_focusedDay) : _focusedDay;
    final end = _view == TasksView.week
        ? _monday(_focusedDay).add(const Duration(days: 6))
        : _focusedDay;
    await Future.wait([
      ref
          .read(tasksProvider.notifier)
          .loadRange(start, end, showLoading: false),
      ref.read(taskUsersProvider.notifier).load(),
      // REQ-MOB-062: with every refresh, on pull to refresh and on resume
      ref.read(waitingApprovalsProvider.notifier).refresh(),
      ref.read(guidanceProvider.notifier).refresh(),
      _prefetchShopping(),
    ]);
  }

  /// REQ-MOB-095: today's and tomorrow's shopping lists on the phone.
  Future<void> _prefetchShopping() async {
    final me = ref.read(myIdProvider);
    if (me == null) return;
    await ShoppingCache.flush();
    await ShoppingCache.prefetch(me);
  }

  /// REQ-MOB-021: ask first; a task that needs approval then says so.
  Future<void> _confirmAndComplete(TaskItem task) async {
    if (!await confirmCompleteTask(context, task) || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    await ref.read(tasksProvider.notifier).completeTask(task.id, task.date);
    if (task.needsApproval) {
      messenger.showSnackBar(const SnackBar(
          content: Text('De taak wordt na bevestiging afgemeld')));
    }
  }

  DateTime _monday(DateTime d) => d.subtract(Duration(days: d.weekday - 1));

  String get _viewLabel => _view == TasksView.day ? 'Dag' : 'Week';

  @override
  Widget build(BuildContext context) {
    // REQ-MOB-054: reload after the AI buddy answered; it may have changed data.
    ref.listen(dataRefreshProvider, (_, __) => _refreshCurrentRange());
    final tasksState = ref.watch(tasksProvider);
    final taskUsersState = ref.watch(taskUsersProvider);
    final taskUsersNotifier = ref.read(taskUsersProvider.notifier);
    final visiblePersons = taskUsersState.users
        .where((u) => taskUsersNotifier.isEnabled(u.id))
        .map((u) => Person(
              id: u.id,
              name: u.name,
              isMe: false,
              profileColor: u.profileColor,
            ))
        .toList();
    final enabledIds = visiblePersons.map((p) => p.id).toSet();

    final features = ref.watch(roleFeaturesProvider);
    final me = ref.watch(myIdProvider);
    final manageableIds = features.supportedMode
        ? <int>{} // REQ-MOB-090: no editing for a supported person
        : taskUsersState.users
            .where((u) => u.canManageTasks)
            .map((u) => u.id)
            .toSet();
    final canManageAny = manageableIds.isNotEmpty;
    if (features.supportedMode) {
      // Only their own tasks, today first
      enabledIds
        ..clear()
        ..addAll(me == null ? <int>{} : {me});
      if (_view != TasksView.day) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) setState(() => _view = TasksView.day);
        });
      }
    }

    final scaffold = Scaffold(
      appBar: AppBar(
        title: Text(features.supportedMode ? 'Taken' : 'Taken – $_viewLabel'),
        actions: [
          Builder(
            builder: (scaffoldContext) => IconButton(
              icon: const Icon(Icons.menu),
              onPressed: () => Scaffold.of(scaffoldContext).openEndDrawer(),
              tooltip: 'Menu',
            ),
          ),
        ],
      ),
      endDrawer: _buildDrawer(context),
      body: Column(
        children: [
          _WaitingApprovalsBar(
              count: ref.watch(waitingApprovalsProvider).length),
          const NowCard(),
          Expanded(
            child: _buildBody(
                tasksState, visiblePersons, enabledIds, manageableIds),
          ),
        ],
      ),
      floatingActionButton: canManageAny
          ? FloatingActionButton(
              onPressed: () => features.canPlan
                  ? _openPlanMenu(context)
                  : _openAddTask(context),
              child: const Icon(Icons.add),
            )
          : null,
    );
    if (!features.supportedMode) return scaffold;
    // Large type for a supported person (REQ-MOB-090)
    return MediaQuery(
      data: MediaQuery.of(context)
          .copyWith(textScaler: const TextScaler.linear(1.3)),
      child: scaffold,
    );
  }

  /// '+' for caregivers and others (REQ-MOB-090): quick task, shopping or the full form.
  Future<void> _openPlanMenu(BuildContext context) async {
    final choice = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              leading: const Icon(Icons.bolt),
              title: const Text('Snelle taak'),
              onTap: () => Navigator.pop(ctx, 'quick'),
            ),
            ListTile(
              leading: const Icon(Icons.shopping_cart),
              title: const Text('Boodschappen'),
              onTap: () => Navigator.pop(ctx, 'shopping'),
            ),
            ListTile(
              leading: const Icon(Icons.edit_calendar),
              title: const Text('Taak met alle opties'),
              onTap: () => Navigator.pop(ctx, 'full'),
            ),
          ],
        ),
      ),
    );
    if (!context.mounted || choice == null) return;
    if (choice == 'full') return _openAddTask(context);
    final saved = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => choice == 'quick'
          ? const QuickTaskSheet()
          : const PlanShoppingSheet(),
    );
    if (saved == true) _refreshCurrentRange();
  }

  Widget _buildBody(
    TasksState tasksState,
    List<Person> persons,
    Set<int> enabledIds,
    Set<int> manageableIds,
  ) {
    if (tasksState.isLoading && tasksState.tasks.isEmpty) {
      return const Center(child: CircularProgressIndicator());
    }
    if (tasksState.error != null && tasksState.tasks.isEmpty) {
      return OutlookRefreshIndicator(
        onRefresh: _refreshCurrentRange,
        child: ListView(
          physics: alwaysScrollable,
          children: [
            const SizedBox(height: 120),
            Icon(Icons.error_outline,
                size: 48, color: Theme.of(context).colorScheme.error),
            const SizedBox(height: 12),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24),
              child: Text(tasksState.error!, textAlign: TextAlign.center),
            ),
            const SizedBox(height: 12),
            Center(
              child: ElevatedButton(
                  onPressed: _loadCurrentRange, child: const Text('Opnieuw')),
            ),
          ],
        ),
      );
    }

    final visibleTasks =
        tasksState.tasks.where((t) => enabledIds.contains(t.personId)).toList();
    final filteredState = TasksState(
      tasks: visibleTasks,
      isLoading: tasksState.isLoading,
      error: tasksState.error,
    );

    switch (_view) {
      case TasksView.day:
        return DayTasksView(
          tasks: filteredState.tasksForDay(_focusedDay),
          persons: persons,
          day: _focusedDay,
          manageableIds: manageableIds,
          onRefresh: _refreshCurrentRange,
          onPrev: () => setState(() {
            _focusedDay = _focusedDay.subtract(const Duration(days: 1));
            _loadCurrentRange();
          }),
          onNext: () => setState(() {
            _focusedDay = _focusedDay.add(const Duration(days: 1));
            _loadCurrentRange();
          }),
          onComplete: _confirmAndComplete,
          onOpen: (task) => _openTask(context, task, persons),
        );
      case TasksView.week:
        final monday = _monday(_focusedDay);
        final days = List.generate(7, (i) => monday.add(Duration(days: i)));
        return WeekTasksView(
          days: days,
          tasksForDay: (day) => filteredState.tasksForDay(day),
          persons: persons,
          manageableIds: manageableIds,
          onRefresh: _refreshCurrentRange,
          onPrev: () => setState(() {
            _focusedDay = _focusedDay.subtract(const Duration(days: 7));
            _loadCurrentRange();
          }),
          onNext: () => setState(() {
            _focusedDay = _focusedDay.add(const Duration(days: 7));
            _loadCurrentRange();
          }),
          onComplete: _confirmAndComplete,
          onOpen: (task) => _openTask(context, task, persons),
        );
    }
  }

  Future<void> _openTask(
    BuildContext context,
    TaskItem task,
    List<Person> persons,
  ) async {
    final canEdit = task.personId != null &&
        ref.read(taskUsersProvider).users.any(
              (u) => u.id == task.personId && u.canManageTasks,
            );
    final features = ref.read(roleFeaturesProvider);
    final navigator = Navigator.of(context);
    Future<bool?> details() => navigator.push<bool>(
          MaterialPageRoute(
            builder: (_) => TaskDetailScreen(
              task: task,
              persons: persons,
              canEdit: canEdit && !features.supportedMode,
            ),
          ),
        );
    final changed = task.isShopping
        ? await navigator.push<bool>(
            MaterialPageRoute(
              builder: (_) => ShoppingTaskScreen(
                task: task,
                canManage: canEdit && !features.supportedMode,
                onDetails: () async {
                  if (await details() == true) _loadCurrentRange();
                },
              ),
            ),
          )
        : await details();
    _refreshCurrentRange();
    if (changed == true) _loadCurrentRange();
  }

  Widget _buildDrawer(BuildContext context) {
    final taskUsersState = ref.watch(taskUsersProvider);
    final features = ref.watch(roleFeaturesProvider);
    if (features.supportedMode) {
      return Drawer(
        child: SafeArea(
          child: ListView(
            children: [
              ListTile(
                leading: const Icon(Icons.settings),
                title: const Text('Instellingen'),
                onTap: () {
                  Navigator.pop(context);
                  Navigator.push(
                      context,
                      MaterialPageRoute(
                          builder: (_) => const SettingsScreen()));
                },
              ),
            ],
          ),
        ),
      );
    }

    return Drawer(
      child: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
              child: Text('Weergave',
                  style: Theme.of(context).textTheme.titleSmall),
            ),
            _viewTile(context, TasksView.day, Icons.today, 'Dag – vandaag'),
            _viewTile(context, TasksView.week, Icons.view_week, 'Week'),
            const Divider(),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
              child: Text('Gebruikers',
                  style: Theme.of(context).textTheme.titleSmall),
            ),
            Expanded(
              child: taskUsersState.isLoading
                  ? const Center(child: CircularProgressIndicator())
                  : taskUsersState.error != null
                      ? Padding(
                          padding: const EdgeInsets.all(16),
                          child: Text(taskUsersState.error!,
                              style: TextStyle(
                                  color: Theme.of(context).colorScheme.error)),
                        )
                      : taskUsersState.users.isEmpty
                          ? const Padding(
                              padding: EdgeInsets.all(16),
                              child:
                                  Text('Geen gebruikers met taken gevonden.'),
                            )
                          : ListView(
                              children: taskUsersState.users
                                  .map((user) => TaskUserSettingsRow(
                                        user: user,
                                        showDivider: true,
                                      ))
                                  .toList(),
                            ),
            ),
            const Divider(),
            if (features.canManageLists)
              ListTile(
                leading: const Icon(Icons.shopping_cart),
                title: const Text('Boodschappenlijsten'),
                onTap: () {
                  Navigator.pop(context);
                  Navigator.push(
                    context,
                    MaterialPageRoute(
                        builder: (_) => const ShoppingListsScreen()),
                  );
                },
              ),
            ListTile(
              leading: const Icon(Icons.settings),
              title: const Text('Instellingen'),
              onTap: () {
                Navigator.pop(context);
                Navigator.push(
                  context,
                  MaterialPageRoute(
                    builder: (_) => const SettingsScreen(),
                  ),
                );
              },
            ),
          ],
        ),
      ),
    );
  }

  ListTile _viewTile(
      BuildContext context, TasksView v, IconData icon, String label) {
    final selected = _view == v;
    return ListTile(
      leading: Icon(icon,
          color: selected ? Theme.of(context).colorScheme.primary : null),
      title: Text(label,
          style: selected
              ? TextStyle(
                  color: Theme.of(context).colorScheme.primary,
                  fontWeight: FontWeight.bold)
              : null),
      selected: selected,
      onTap: () {
        setState(() {
          _view = v;
          _focusedDay = DateTime.now();
        });
        Navigator.pop(context);
        _loadCurrentRange();
      },
    );
  }

  void _openAddTask(BuildContext context) {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => AddTaskSheet(
        initialDate: _focusedDay,
        onSaved: (_) {
          // Already added optimistically in addTaskWithPayload.
        },
      ),
    );
  }
}

/// 'N taken wachten op bevestiging' at the top of the Taken tab (REQ-MOB-062).
class _WaitingApprovalsBar extends StatelessWidget {
  final int count;

  const _WaitingApprovalsBar({required this.count});

  @override
  Widget build(BuildContext context) {
    final text = waitingBarText(count);
    if (text == null) return const SizedBox.shrink();
    final scheme = Theme.of(context).colorScheme;
    return Material(
      color: scheme.tertiaryContainer,
      child: InkWell(
        onTap: () => Navigator.of(context).push(
            MaterialPageRoute(builder: (_) => const WaitingApprovalsScreen())),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
          child: Row(
            children: [
              Icon(Icons.hourglass_top, color: scheme.onTertiaryContainer),
              const SizedBox(width: 12),
              Expanded(
                child: Text(text,
                    style: TextStyle(
                        color: scheme.onTertiaryContainer,
                        fontWeight: FontWeight.w600)),
              ),
              Icon(Icons.chevron_right, color: scheme.onTertiaryContainer),
            ],
          ),
        ),
      ),
    );
  }
}
