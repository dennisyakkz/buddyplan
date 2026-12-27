import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';

import '../../core/api_client.dart';
import '../../core/network_utils.dart';
import '../../models/task_item.dart';
import '../../providers/role_provider.dart';
import '../../providers/task_users_provider.dart';
import '../../providers/tasks_provider.dart';
import '../../shopping/shopping.dart';
import '../../shopping/shopping_api.dart';
import 'shopping_list_edit_screen.dart';
import 'shopping_lists_screen.dart';

String _iso(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

/// The person a new quick or shopping task is for when the sheet opens (REQ-MOB-091).
int? _initialPerson(WidgetRef ref) {
  final users = ref.read(taskUsersProvider).users;
  final me = ref.read(myIdProvider);
  return quickTaskPerson(
    manageableSupported: users
        .where((u) => u.canManageTasks && u.role == roleSupported)
        .map((u) => u.id)
        .toList(),
    me: me,
    meManageable: users.any((u) => u.id == me && u.canManageTasks),
  );
}

Widget _personField(WidgetRef ref, int? value, ValueChanged<int?> onChanged) {
  final users = ref
      .watch(taskUsersProvider)
      .users
      .where((u) => u.canManageTasks)
      .toList();
  return DropdownButtonFormField<int>(
    initialValue: users.any((u) => u.id == value) ? value : null,
    decoration: const InputDecoration(
        labelText: 'Voor wie', border: OutlineInputBorder()),
    items: [
      for (final u in users) DropdownMenuItem(value: u.id, child: Text(u.name)),
    ],
    onChanged: onChanged,
  );
}

Future<DateTime?> _pickDate(BuildContext context, DateTime current) =>
    showDatePicker(
      context: context,
      initialDate: current,
      firstDate: DateTime.now().subtract(const Duration(days: 1)),
      lastDate: DateTime.now().add(const Duration(days: 365)),
      locale: const Locale('nl'),
    );

/// 'Snelle taak' (REQ-MOB-091): a title and a person; today, once, no time.
/// Date, time and steps fold out under 'Meer opties'.
class QuickTaskSheet extends ConsumerStatefulWidget {
  const QuickTaskSheet({super.key});

  @override
  ConsumerState<QuickTaskSheet> createState() => _QuickTaskSheetState();
}

class _QuickTaskSheetState extends ConsumerState<QuickTaskSheet> {
  final _title = TextEditingController();
  int? _person;
  DateTime _date = DateTime.now();
  TimeOfDay? _time;
  final List<TextEditingController> _steps = [];
  bool _more = false;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _person = _initialPerson(ref);
  }

  Future<void> _save() async {
    final title = _title.text.trim();
    if (title.isEmpty || _person == null) {
      setState(
          () => _error = title.isEmpty ? 'Vul een titel in' : 'Kies voor wie');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    final payload = {
      'title': title,
      'description': '',
      'icon': 'default',
      'repeat_type': 'once',
      'anchor_date': _iso(_date),
    };
    final steps =
        _steps.map((c) => c.text.trim()).where((t) => t.isNotEmpty).toList();
    try {
      if (_time == null && steps.isEmpty) {
        // Works offline too: queued like any new task
        await ref.read(tasksProvider.notifier).addTaskWithPayload(
              personId: _person!,
              apiPayload: payload,
              optimistic: TaskItem(
                id: 'local-${DateTime.now().millisecondsSinceEpoch}',
                title: title,
                description: '',
                icon: 'default',
                personId: _person,
                date: _date,
                completed: false,
              ),
            );
      } else {
        final created = await ApiClient.instance.createTask(_person!, payload);
        final id = created['id'];
        if (_time != null) {
          final t =
              '${_time!.hour.toString().padLeft(2, '0')}:${_time!.minute.toString().padLeft(2, '0')}';
          await ApiClient.instance.dio.put('/api/tasks/$id/guidance',
              data: {'moment_kind': 'at', 'moment_time': t});
        }
        if (steps.isNotEmpty) {
          await ApiClient.instance.dio.put('/api/tasks/$id/steps', data: {
            'steps': [
              for (final s in steps) {'text': s}
            ],
          });
        }
        await ref.read(tasksProvider.notifier).loadRange(_date, _date);
      }
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      setState(() {
        _saving = false;
        _error = isNetworkError(e)
            ? 'Geen verbinding: een tijd of stappen kunnen alleen online'
            : apiMessage(e, 'Opslaan is mislukt');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.only(
          left: 16,
          right: 16,
          top: 16,
          // keyboard plus the system navigation bar, so the button stays visible
          bottom: MediaQuery.of(context).viewInsets.bottom +
              MediaQuery.of(context).padding.bottom +
              16),
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('Snelle taak', style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 12),
            TextField(
              controller: _title,
              autofocus: true,
              maxLength: 200,
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => _save(),
              decoration: const InputDecoration(
                  labelText: 'Wat moet er gebeuren?',
                  border: OutlineInputBorder(),
                  counterText: ''),
            ),
            const SizedBox(height: 12),
            _personField(ref, _person, (v) => setState(() => _person = v)),
            TextButton.icon(
              onPressed: () => setState(() => _more = !_more),
              icon: Icon(_more ? Icons.expand_less : Icons.expand_more),
              label: const Text('Meer opties'),
            ),
            if (_more) ...[
              ListTile(
                leading: const Icon(Icons.event),
                title: Text(DateFormat('EEEE d MMMM', 'nl_NL').format(_date)),
                onTap: () async {
                  final d = await _pickDate(context, _date);
                  if (d != null) setState(() => _date = d);
                },
              ),
              ListTile(
                leading: const Icon(Icons.schedule),
                title:
                    Text(_time == null ? 'Geen tijd' : _time!.format(context)),
                trailing: _time == null
                    ? null
                    : IconButton(
                        icon: const Icon(Icons.clear),
                        onPressed: () => setState(() => _time = null)),
                onTap: () async {
                  final t = await showTimePicker(
                      context: context, initialTime: TimeOfDay.now());
                  if (t != null) setState(() => _time = t);
                },
              ),
              for (var i = 0; i < _steps.length; i++)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: TextField(
                    controller: _steps[i],
                    maxLength: 120,
                    decoration: InputDecoration(
                      labelText: 'Stap ${i + 1}',
                      counterText: '',
                      suffixIcon: IconButton(
                        icon: const Icon(Icons.delete_outline),
                        onPressed: () => setState(() => _steps.removeAt(i)),
                      ),
                    ),
                  ),
                ),
              if (_steps.length < 20)
                TextButton.icon(
                  onPressed: () =>
                      setState(() => _steps.add(TextEditingController())),
                  icon: const Icon(Icons.add),
                  label: const Text('Stap toevoegen'),
                ),
            ],
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_error!,
                    style:
                        TextStyle(color: Theme.of(context).colorScheme.error)),
              ),
            const SizedBox(height: 12),
            FilledButton(
              onPressed: _saving ? null : _save,
              child: _saving
                  ? const SizedBox(
                      height: 20,
                      width: 20,
                      child: CircularProgressIndicator(strokeWidth: 2))
                  : const Text('Opslaan'),
            ),
          ],
        ),
      ),
    );
  }
}

/// 'Boodschappen' (REQ-MOB-092): choose a list or make a new one, then the
/// person and date; the task gets the list.
class PlanShoppingSheet extends ConsumerStatefulWidget {
  const PlanShoppingSheet({super.key});

  @override
  ConsumerState<PlanShoppingSheet> createState() => _PlanShoppingSheetState();
}

class _PlanShoppingSheetState extends ConsumerState<PlanShoppingSheet> {
  List<ShoppingList>? _lists;
  ShoppingList? _chosen;
  final _title = TextEditingController(text: 'Boodschappen doen');
  int? _person;
  DateTime _date = DateTime.now();
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _person = _initialPerson(ref);
    _load();
  }

  Future<void> _load() async {
    try {
      final lists = await ShoppingApi.instance.lists();
      if (mounted) setState(() => _lists = lists);
    } catch (e) {
      if (mounted) {
        setState(() => _error = isNetworkError(e)
            ? 'Geen verbinding: boodschappen plannen kan alleen online'
            : 'De lijsten laden is mislukt');
      }
    }
  }

  Future<void> _newList() async {
    final created = await createShoppingList(context);
    if (created == null || !mounted) return;
    await Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => ShoppingListEditScreen(listId: created.id)));
    final fresh = await ShoppingApi.instance.list(created.id);
    await _load();
    if (mounted) setState(() => _chosen = fresh);
  }

  Future<void> _save() async {
    if (_chosen == null || _person == null || _title.text.trim().isEmpty) {
      setState(
          () => _error = _chosen == null ? 'Kies een lijst' : 'Kies voor wie');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await ApiClient.instance.createTask(_person!, {
        'title': _title.text.trim(),
        'description': '',
        'icon': 'md:shopping_cart',
        'repeat_type': 'once',
        'anchor_date': _iso(_date),
        'shopping_list_id': _chosen!.id,
      });
      await ref.read(tasksProvider.notifier).loadRange(_date, _date);
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      setState(() {
        _saving = false;
        _error = isNetworkError(e)
            ? 'Geen verbinding: boodschappen plannen kan alleen online'
            : apiMessage(e, 'Opslaan is mislukt');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final lists = _lists;
    return Padding(
      padding: EdgeInsets.only(
          left: 16,
          right: 16,
          top: 16,
          // keyboard plus the system navigation bar, so the button stays visible
          bottom: MediaQuery.of(context).viewInsets.bottom +
              MediaQuery.of(context).padding.bottom +
              16),
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('Boodschappen', style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 8),
            if (lists == null && _error == null)
              const Center(child: CircularProgressIndicator()),
            if (lists != null) ...[
              RadioGroup<int>(
                groupValue: _chosen?.id,
                onChanged: (id) => setState(
                    () => _chosen = lists.firstWhere((l) => l.id == id)),
                child: Column(
                  children: [
                    for (final l in lists)
                      RadioListTile<int>(
                        value: l.id,
                        secondary:
                            Icon(l.favourite ? Icons.star : Icons.list_alt),
                        title: Text(l.name),
                        subtitle: Text(
                            '${l.storeName} · ${l.itemCount} ${l.itemCount == 1 ? 'artikel' : 'artikelen'}'),
                      ),
                  ],
                ),
              ),
              TextButton.icon(
                onPressed: _newList,
                icon: const Icon(Icons.add),
                label: const Text('Nieuwe lijst'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _title,
                maxLength: 200,
                decoration: const InputDecoration(
                    labelText: 'Titel',
                    border: OutlineInputBorder(),
                    counterText: ''),
              ),
              const SizedBox(height: 12),
              _personField(ref, _person, (v) => setState(() => _person = v)),
              ListTile(
                leading: const Icon(Icons.event),
                title: Text(DateFormat('EEEE d MMMM', 'nl_NL').format(_date)),
                onTap: () async {
                  final d = await _pickDate(context, _date);
                  if (d != null) setState(() => _date = d);
                },
              ),
            ],
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_error!,
                    style:
                        TextStyle(color: Theme.of(context).colorScheme.error)),
              ),
            const SizedBox(height: 12),
            FilledButton(
              onPressed: _saving || lists == null ? null : _save,
              child: const Text('Opslaan'),
            ),
          ],
        ),
      ),
    );
  }
}
