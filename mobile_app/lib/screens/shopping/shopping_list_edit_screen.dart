import 'dart:async';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../../shopping/shopping.dart';
import '../../shopping/shopping_api.dart';
import 'shopping_photo.dart';
import 'store_web_screen.dart';

/// Change a shopping list (REQ-MOB-098): items by name with earlier products
/// as suggestions, quantity, order, swipe away, and photos. Every change is
/// saved at once.
class ShoppingListEditScreen extends StatefulWidget {
  final int listId;

  const ShoppingListEditScreen({super.key, required this.listId});

  @override
  State<ShoppingListEditScreen> createState() => _ShoppingListEditScreenState();
}

class _ShoppingListEditScreenState extends State<ShoppingListEditScreen> {
  ShoppingList? _list;
  Store? _store;
  String? _error;
  bool _busy = false;
  final _newItem = TextEditingController();
  List<ShoppingItem> _suggestions = [];
  Timer? _suggestTimer;

  @override
  void initState() {
    super.initState();
    _load();
    _newItem.addListener(_onTyping);
  }

  @override
  void dispose() {
    _suggestTimer?.cancel();
    _newItem.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final results = await Future.wait([
        ShoppingApi.instance.list(widget.listId),
        ShoppingApi.instance.stores()
      ]);
      final list = results[0] as ShoppingList;
      final stores = results[1] as List<Store>;
      setState(() {
        _list = list;
        _store = stores.firstWhere((s) => s.id == list.store,
            orElse: () => Store(id: list.store, name: list.storeName));
      });
    } catch (e) {
      setState(() => _error = 'De lijst laden is mislukt.');
    }
  }

  String _message(Object e) {
    if (e is DioException && e.response?.data is Map) {
      final detail = (e.response!.data as Map)['detail'];
      if (detail is String) return detail;
    }
    return 'Opslaan is mislukt';
  }

  /// Saves the list; false when that failed (the error is already shown).
  Future<bool> _save({String? name, bool? favourite}) async {
    final list = _list!;
    setState(() => _busy = true);
    try {
      final saved = await ShoppingApi.instance
          .update(list.id, name: name, favourite: favourite, items: list.items);
      if (mounted) setState(() => _list = saved);
      return true;
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(_message(e))));
        await _load();
      }
      return false;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _onTyping() {
    _suggestTimer?.cancel();
    final text = _newItem.text.trim();
    // from the first character on (REQ-BE-195)
    if (text.isEmpty) {
      if (_suggestions.isNotEmpty) setState(() => _suggestions = []);
      return;
    }
    _suggestTimer = Timer(const Duration(milliseconds: 250), () async {
      try {
        final found = await ShoppingApi.instance
            .suggestions(_list!.store, text, listId: _list!.id);
        if (mounted && _newItem.text.trim() == text) {
          setState(() => _suggestions = openSuggestions(found, _list!.items));
        }
      } catch (_) {}
    });
  }

  Future<void> _add(ShoppingItem item) async {
    if (item.name.trim().isEmpty) return;
    item.name = item.name.trim();
    _newItem.clear();
    setState(() {
      _list!.items.add(item);
      _suggestions = [];
    });
    await _save();
  }

  Future<void> _rename() async {
    final ctrl = TextEditingController(text: _list!.name);
    final name = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Naam van de lijst'),
        content: TextField(controller: ctrl, autofocus: true, maxLength: 60),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('Annuleren')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, ctrl.text),
              child: const Text('Opslaan')),
        ],
      ),
    );
    if (name != null && name.trim().isNotEmpty) await _save(name: name.trim());
  }

  Future<void> _editItem(ShoppingItem item) async {
    final name = TextEditingController(text: item.name);
    final note = TextEditingController(text: item.note);
    final store = _store!;
    final action = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => Padding(
        padding: EdgeInsets.only(
            left: 16,
            right: 16,
            top: 16,
            bottom: MediaQuery.of(ctx).viewInsets.bottom + 16),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(children: [
              ShoppingPhoto(url: item.photoUrl, size: 72),
              const SizedBox(width: 12),
              Expanded(
                child: TextField(
                    controller: name,
                    maxLength: 80,
                    decoration: const InputDecoration(labelText: 'Naam')),
              ),
            ]),
            TextField(
                controller: note,
                maxLength: 120,
                decoration: const InputDecoration(
                    labelText: 'Opmerking', hintText: 'bijv. de kleine fles')),
            if (store.hasSearch)
              ListTile(
                leading: const Icon(Icons.travel_explore),
                title: Text('Foto zoeken bij ${store.name}'),
                onTap: () => Navigator.pop(ctx, 'web'),
              ),
            ListTile(
              leading: const Icon(Icons.photo_camera),
              title: const Text('Foto maken'),
              onTap: () => Navigator.pop(ctx, 'camera'),
            ),
            ListTile(
              leading: const Icon(Icons.photo_library),
              title: const Text('Foto kiezen'),
              onTap: () => Navigator.pop(ctx, 'gallery'),
            ),
            if (item.photoUrl != null)
              ListTile(
                leading: const Icon(Icons.hide_image),
                title: const Text('Foto verwijderen'),
                onTap: () => Navigator.pop(ctx, 'nophoto'),
              ),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, 'save'),
                child: const Text('Opslaan')),
          ],
        ),
      ),
    );
    if (action == null) return;
    if (name.text.trim().isNotEmpty) item.name = name.text.trim();
    item.note = note.text.trim();
    switch (action) {
      case 'web':
        await _photoFromWeb(item);
        return;
      case 'camera':
        await _photoFromPicker(item, ImageSource.camera);
        return;
      case 'gallery':
        await _photoFromPicker(item, ImageSource.gallery);
        return;
      case 'nophoto':
        item.photoId = null;
        item.photoUrl = null;
    }
    if (await _save()) _photoNotice(item);
  }

  /// The photo belongs to the product, in every list (REQ-MOB-098).
  void _photoNotice(ShoppingItem item) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(photoNoticeText(item.name))));
  }

  Future<void> _photoFromWeb(ShoppingItem item) async {
    final picked = await Navigator.of(context).push<PickedImage>(
      MaterialPageRoute(
          builder: (_) => StoreWebScreen(store: _store!, query: item.name)),
    );
    if (picked == null) return;
    setState(() => _busy = true);
    try {
      // The app downloads the image; only the image goes to the backend (REQ-BE-194)
      final resp = await Dio().get<List<int>>(
        picked.url,
        options: Options(responseType: ResponseType.bytes, headers: {
          'User-Agent':
              'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36',
        }),
      );
      final (id, url) = await ShoppingApi.instance.uploadPhoto(
          _list!.store, Uint8List.fromList(resp.data!),
          sourceUrl: picked.url);
      item.photoId = id;
      item.photoUrl = url;
      if (item.name.isEmpty && picked.description.isNotEmpty) {
        item.name = picked.description;
      }
      if (await _save()) _photoNotice(item);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text('De foto ophalen is mislukt: ${_message(e)}')));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _photoFromPicker(ShoppingItem item, ImageSource source) async {
    final file = await ImagePicker()
        .pickImage(source: source, maxWidth: 1024, maxHeight: 1024);
    if (file == null) return;
    setState(() => _busy = true);
    try {
      final (id, url) = await ShoppingApi.instance.uploadPhoto(
          _list!.store, await file.readAsBytes(),
          filename: file.name);
      item.photoId = id;
      item.photoUrl = url;
      if (await _save()) _photoNotice(item);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(_message(e))));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final list = _list;
    return Scaffold(
      appBar: AppBar(
        title: GestureDetector(
          onTap: list == null ? null : _rename,
          child: Text(list?.name ?? 'Lijst'),
        ),
        actions: [
          if (list != null)
            IconButton(
              icon: Icon(list.favourite ? Icons.star : Icons.star_border),
              tooltip: 'Favoriet',
              onPressed: () => _save(favourite: !list.favourite),
            ),
          if (list != null)
            IconButton(
                icon: const Icon(Icons.edit),
                tooltip: 'Naam wijzigen',
                onPressed: _rename),
        ],
        bottom: _busy
            ? const PreferredSize(
                preferredSize: Size.fromHeight(3),
                child: LinearProgressIndicator())
            : null,
      ),
      body: list == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Text(_error!))
          : Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
                  child: Text(list.storeName,
                      style: Theme.of(context).textTheme.titleSmall),
                ),
                Padding(
                  padding: const EdgeInsets.all(12),
                  child: TextField(
                    controller: _newItem,
                    maxLength: 80,
                    textInputAction: TextInputAction.done,
                    onSubmitted: (v) => _add(ShoppingItem(name: v)),
                    decoration: InputDecoration(
                      labelText: 'Artikel toevoegen',
                      counterText: '',
                      border: const OutlineInputBorder(),
                      suffixIcon: IconButton(
                        icon: const Icon(Icons.add),
                        onPressed: () =>
                            _add(ShoppingItem(name: _newItem.text)),
                      ),
                    ),
                  ),
                ),
                if (_suggestions.isNotEmpty)
                  Material(
                    elevation: 2,
                    child: Column(
                      children: [
                        for (final s in _suggestions)
                          ListTile(
                            dense: true,
                            leading: ShoppingPhoto(url: s.photoUrl, size: 40),
                            title: Text(s.name),
                            onTap: () => _add(ShoppingItem(
                                productId: s.productId,
                                name: s.name,
                                photoId: s.photoId,
                                photoUrl: s.photoUrl)),
                          ),
                      ],
                    ),
                  ),
                Expanded(
                  child: list.items.isEmpty
                      ? const Center(child: Text('Nog geen artikelen.'))
                      : ReorderableListView.builder(
                          itemCount: list.items.length,
                          onReorder: (from, to) {
                            setState(() {
                              if (to > from) to -= 1;
                              list.items.insert(to, list.items.removeAt(from));
                            });
                            _save();
                          },
                          itemBuilder: (context, i) {
                            final item = list.items[i];
                            return Dismissible(
                              key: ObjectKey(item),
                              direction: DismissDirection.endToStart,
                              background: Container(
                                color: Theme.of(context).colorScheme.error,
                                alignment: Alignment.centerRight,
                                padding: const EdgeInsets.only(right: 20),
                                child: const Icon(Icons.delete,
                                    color: Colors.white),
                              ),
                              onDismissed: (_) {
                                setState(() => list.items.remove(item));
                                _save();
                              },
                              child: ListTile(
                                leading: ShoppingPhoto(url: item.photoUrl),
                                title: Text(item.name),
                                subtitle:
                                    item.note.isEmpty ? null : Text(item.note),
                                onTap: () => _editItem(item),
                                trailing: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    IconButton(
                                      icon: const Icon(Icons.remove),
                                      onPressed: item.quantity <= 1
                                          ? null
                                          : () {
                                              setState(() => item.quantity--);
                                              _save();
                                            },
                                    ),
                                    Text('${item.quantity}'),
                                    IconButton(
                                      icon: const Icon(Icons.add),
                                      onPressed: item.quantity >= 99
                                          ? null
                                          : () {
                                              setState(() => item.quantity++);
                                              _save();
                                            },
                                    ),
                                    ReorderableDragStartListener(
                                      index: i,
                                      child: const Icon(Icons.drag_handle),
                                    ),
                                  ],
                                ),
                              ),
                            );
                          },
                        ),
                ),
              ],
            ),
    );
  }
}
