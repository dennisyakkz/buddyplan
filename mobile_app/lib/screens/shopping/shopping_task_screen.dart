import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network_utils.dart';
import '../../models/task_item.dart';
import '../../providers/tasks_provider.dart';
import '../../shopping/shopping.dart';
import '../../shopping/shopping_api.dart';
import '../../shopping/shopping_cache.dart';
import '../../widgets/complete_task_dialog.dart';
import 'shopping_list_edit_screen.dart';
import 'shopping_photo.dart';
import 'slideshow_screen.dart';

/// A shopping task: the photo list for a supported person (REQ-MOB-093) or a
/// plain checklist for everyone else (REQ-MOB-096).
class ShoppingTaskScreen extends ConsumerStatefulWidget {
  final TaskItem task;

  /// May change the task: open its list or choose another (REQ-MOB-092).
  final bool canManage;

  /// Opens the ordinary task details (for managers).
  final VoidCallback? onDetails;

  const ShoppingTaskScreen(
      {super.key, required this.task, this.canManage = false, this.onDetails});

  @override
  ConsumerState<ShoppingTaskScreen> createState() => _ShoppingTaskScreenState();
}

class _ShoppingTaskScreenState extends ConsumerState<ShoppingTaskScreen> {
  ShoppingTaskView? _view;
  String? _error;

  String get _date => widget.task.date.toIso8601String().split('T').first;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final view = await ShoppingCache.load(int.parse(widget.task.id), _date);
      if (mounted) setState(() => _view = view);
    } catch (e) {
      if (mounted) {
        setState(() => _error = isNetworkError(e)
            ? 'Geen verbinding en dit lijstje staat nog niet op de telefoon.'
            : 'Het lijstje laden is mislukt.');
      }
    }
  }

  Future<void> _mark(ShoppingItem item, String? state) async {
    final view = _view!;
    setState(() => item.mark = state);
    try {
      final fresh = await ShoppingCache.mark(view, item, state);
      if (mounted) setState(() => _view = fresh);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('Afvinken is mislukt')));
        _load();
      }
    }
  }

  Future<void> _complete() async {
    if (!await confirmCompleteTask(context, widget.task) || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    final navigator = Navigator.of(context);
    await ref
        .read(tasksProvider.notifier)
        .completeTask(widget.task.id, widget.task.date);
    if (widget.task.needsApproval) {
      messenger.showSnackBar(const SnackBar(
          content: Text('De taak wordt na bevestiging afgemeld')));
    }
    navigator.pop(true);
  }

  Future<void> _openSlideshow(int index) async {
    await Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => SlideshowScreen(
        view: _view!,
        startIndex: index,
        onMark: _mark,
        onComplete: widget.task.isReported ? null : _complete,
      ),
    ));
    if (mounted) setState(() {});
  }

  Future<void> _editList() async {
    await Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => ShoppingListEditScreen(listId: _view!.listId)));
    _load();
  }

  Future<void> _otherList() async {
    final lists = await ShoppingApi.instance.lists();
    if (!mounted) return;
    final chosen = await showModalBottomSheet<ShoppingList>(
      context: context,
      builder: (ctx) => ListView(
        children: [
          const ListTile(title: Text('Kies een lijst')),
          for (final l in lists)
            ListTile(
              leading: Icon(l.favourite ? Icons.star : Icons.list_alt),
              title: Text(l.name),
              subtitle: Text('${l.storeName} · ${l.itemCount} artikelen'),
              onTap: () => Navigator.pop(ctx, l),
            ),
        ],
      ),
    );
    if (chosen == null) return;
    await ShoppingApi.instance
        .setTaskList(int.parse(widget.task.id), chosen.id);
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final view = _view;
    return Scaffold(
      appBar: AppBar(
        title: Text(view?.listName ?? widget.task.title),
        actions: [
          if (view != null && !view.photos)
            Center(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12),
                child: Text(checklistCounter(view.openCount)),
              ),
            ),
          if (widget.canManage && view != null)
            PopupMenuButton<String>(
              onSelected: (v) {
                if (v == 'edit') _editList();
                if (v == 'other') _otherList();
                if (v == 'details') widget.onDetails?.call();
              },
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'edit', child: Text('Lijst bewerken')),
                PopupMenuItem(value: 'other', child: Text('Andere lijst')),
                PopupMenuItem(value: 'details', child: Text('Taakdetails')),
              ],
            ),
        ],
      ),
      body: view == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Padding(
                      padding: const EdgeInsets.all(24),
                      child: Text(_error!, textAlign: TextAlign.center)))
          : RefreshIndicator(
              onRefresh: _load,
              child: view.photos ? _photoList(view) : _checklist(view),
            ),
    );
  }

  /// REQ-MOB-093: large 'Nog X artikelen', open items first, tap for the slideshow.
  Widget _photoList(ShoppingTaskView view) {
    final ordered = displayOrder(view.items);
    final scheme = Theme.of(context).colorScheme;
    return ListView(
      padding: const EdgeInsets.only(bottom: 24),
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 20, 16, 12),
          child: Text(
            view.openCount == 0
                ? 'Alles gedaan!'
                : openCountText(view.openCount),
            style: Theme.of(context)
                .textTheme
                .headlineMedium
                ?.copyWith(fontWeight: FontWeight.bold),
          ),
        ),
        for (final item in ordered)
          Opacity(
            opacity: item.isOpen ? 1 : 0.45,
            child: ListTile(
              minVerticalPadding: 10,
              leading: ShoppingPhoto(url: item.photoUrl, size: 64),
              title: Text(item.name,
                  style: TextStyle(
                      fontSize: 20,
                      decoration:
                          item.isOpen ? null : TextDecoration.lineThrough)),
              subtitle: Text(
                [
                  quantityText(item.quantity),
                  if (item.note.isNotEmpty) item.note
                ].join(' · '),
                style: const TextStyle(fontSize: 16),
              ),
              trailing: item.mark == 'picked'
                  ? Icon(Icons.check_circle, color: scheme.primary, size: 32)
                  : item.mark == 'missing'
                      ? Icon(Icons.cancel, color: scheme.error, size: 32)
                      : const Icon(Icons.chevron_right),
              onTap: () => _openSlideshow(view.items.indexOf(item)),
            ),
          ),
        if (view.openCount == 0 && view.canMark && !widget.task.isReported)
          Padding(
            padding: const EdgeInsets.all(16),
            child: FilledButton.icon(
              onPressed: _complete,
              icon: const Icon(Icons.check),
              label: const Text('Taak afmelden'),
            ),
          ),
      ],
    );
  }

  /// REQ-MOB-096: check boxes, names only; read-only for who may not tick.
  Widget _checklist(ShoppingTaskView view) {
    return ListView(
      children: [
        for (final item in view.items)
          CheckboxListTile(
            value: item.mark != null,
            onChanged: view.canMark
                ? (v) => _mark(item, v == true ? 'picked' : null)
                : null,
            title: Text(
              '${quantityText(item.quantity)} ${item.name}',
              style: TextStyle(
                  decoration:
                      item.mark != null ? TextDecoration.lineThrough : null),
            ),
            subtitle: item.note.isNotEmpty ? Text(item.note) : null,
            controlAffinity: ListTileControlAffinity.leading,
          ),
        if (view.openCount == 0 && view.canMark && !widget.task.isReported)
          Padding(
            padding: const EdgeInsets.all(16),
            child: FilledButton.icon(
              onPressed: _complete,
              icon: const Icon(Icons.check),
              label: const Text('Taak afmelden'),
            ),
          ),
      ],
    );
  }
}
