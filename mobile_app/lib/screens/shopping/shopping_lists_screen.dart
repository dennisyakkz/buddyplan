import 'package:dio/dio.dart';
import 'package:flutter/material.dart';

import '../../shopping/shopping.dart';
import '../../shopping/shopping_api.dart';
import 'shopping_list_edit_screen.dart';
import 'shopping_photo.dart';

/// Asks for a store and a name and makes the list (REQ-MOB-098); null when cancelled.
Future<ShoppingList?> createShoppingList(BuildContext context) async {
  final stores = await ShoppingApi.instance.stores();
  if (!context.mounted) return null;
  final name = TextEditingController();
  var store = stores.first.id;
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => StatefulBuilder(
      builder: (ctx, setLocal) => AlertDialog(
        title: const Text('Nieuwe lijst'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            DropdownButtonFormField<String>(
              initialValue: store,
              decoration: const InputDecoration(labelText: 'Winkel'),
              items: [
                for (final s in stores)
                  DropdownMenuItem(
                    value: s.id,
                    // the store's logo (REQ-BE-193), when it has one
                    child: Row(children: [
                      if (s.logoUrl != null) ...[
                        ShoppingPhoto(url: s.logoUrl, size: 28),
                        const SizedBox(width: 10),
                      ],
                      Text(s.name),
                    ]),
                  ),
              ],
              onChanged: (v) => setLocal(() => store = v ?? store),
            ),
            const SizedBox(height: 16),
            TextField(
              controller: name,
              autofocus: true,
              maxLength: 60,
              decoration: const InputDecoration(labelText: 'Naam'),
            ),
          ],
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Annuleren')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Maken')),
        ],
      ),
    ),
  );
  if (ok != true || name.text.trim().isEmpty) return null;
  try {
    return await ShoppingApi.instance.create(name.text.trim(), store);
  } catch (e) {
    if (context.mounted) {
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(apiMessage(e))));
    }
    return null;
  }
}

String apiMessage(Object e, [String fallback = 'Dat is mislukt']) {
  if (e is DioException && e.response?.data is Map) {
    final detail = (e.response!.data as Map)['detail'];
    if (detail is String) return detail;
  }
  return fallback;
}

/// 'Boodschappenlijsten' (REQ-MOB-098): the lists by store, favourites first.
class ShoppingListsScreen extends StatefulWidget {
  const ShoppingListsScreen({super.key});

  @override
  State<ShoppingListsScreen> createState() => _ShoppingListsScreenState();
}

class _ShoppingListsScreenState extends State<ShoppingListsScreen> {
  List<ShoppingList>? _lists;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final lists = await ShoppingApi.instance.lists();
      if (mounted) setState(() => _lists = lists);
    } catch (e) {
      if (mounted) setState(() => _error = 'De lijsten laden is mislukt.');
    }
  }

  Future<void> _open(int id) async {
    await Navigator.of(context).push(
        MaterialPageRoute(builder: (_) => ShoppingListEditScreen(listId: id)));
    _load();
  }

  Future<void> _new() async {
    final created = await createShoppingList(context);
    if (created != null) await _open(created.id);
  }

  Future<void> _menu(ShoppingList list, String action) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      switch (action) {
        case 'fav':
          await ShoppingApi.instance
              .update(list.id, favourite: !list.favourite);
        case 'copy':
          await ShoppingApi.instance.copy(list.id);
        case 'delete':
          final ok = await showDialog<bool>(
            context: context,
            builder: (ctx) => AlertDialog(
              title: const Text('Lijst verwijderen?'),
              content: Text(list.name),
              actions: [
                TextButton(
                    onPressed: () => Navigator.pop(ctx, false),
                    child: const Text('Annuleren')),
                FilledButton(
                    onPressed: () => Navigator.pop(ctx, true),
                    child: const Text('Verwijderen')),
              ],
            ),
          );
          if (ok == true) await ShoppingApi.instance.delete(list.id);
      }
    } catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(apiMessage(e))));
    }
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final lists = _lists;
    final groups = <String, List<ShoppingList>>{};
    for (final l in lists ?? <ShoppingList>[]) {
      groups
          .putIfAbsent(l.favourite ? 'Favorieten' : l.storeName, () => [])
          .add(l);
    }
    return Scaffold(
      appBar: AppBar(title: const Text('Boodschappenlijsten')),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _new,
        icon: const Icon(Icons.add),
        label: const Text('Nieuwe lijst'),
      ),
      body: lists == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Text(_error!))
          : RefreshIndicator(
              onRefresh: _load,
              child: lists.isEmpty
                  ? ListView(children: const [
                      SizedBox(height: 120),
                      Center(child: Text('Nog geen lijsten.')),
                    ])
                  : ListView(
                      padding: const EdgeInsets.only(bottom: 88),
                      children: [
                        for (final entry in groups.entries) ...[
                          Padding(
                            padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
                            child: Text(entry.key,
                                style: Theme.of(context).textTheme.titleSmall),
                          ),
                          for (final l in entry.value)
                            ListTile(
                              leading: Icon(
                                  l.favourite ? Icons.star : Icons.list_alt),
                              title: Text(l.name),
                              subtitle: Text([
                                l.storeName,
                                '${l.itemCount} ${l.itemCount == 1 ? 'artikel' : 'artikelen'}',
                                if (l.tasks.isNotEmpty)
                                  '${l.tasks.length} ${l.tasks.length == 1 ? 'taak' : 'taken'}',
                              ].join(' · ')),
                              onTap: () => _open(l.id),
                              trailing: PopupMenuButton<String>(
                                onSelected: (a) => _menu(l, a),
                                itemBuilder: (_) => [
                                  PopupMenuItem(
                                      value: 'fav',
                                      child: Text(l.favourite
                                          ? 'Geen favoriet meer'
                                          : 'Favoriet')),
                                  const PopupMenuItem(
                                      value: 'copy', child: Text('Kopiëren')),
                                  const PopupMenuItem(
                                      value: 'delete',
                                      child: Text('Verwijderen')),
                                ],
                              ),
                            ),
                        ],
                      ],
                    ),
            ),
    );
  }
}
