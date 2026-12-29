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
  final _scroll = ScrollController();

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
    _scroll.dispose();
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
    if (e is TimeoutException) return 'het duurde te lang';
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

  void _tell(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  /// REQ-BE-198: a name that is already a product of the store asks whether
  /// to replace it. True to go on (with [item] made that product after 'Ja'),
  /// false when nothing may be saved ('Nee', or the product is already on the
  /// list).
  Future<bool> _checkProduct(ShoppingItem item, String name,
      {ShoppingItem? self}) async {
    final twin = sameOnList(_list!.items, name, self: self);
    if (twin != null) {
      _tell(onListText(twin.name));
      return false;
    }
    List<ShoppingItem> found;
    try {
      found = await ShoppingApi.instance.suggestions(_list!.store, name);
    } catch (_) {
      return true; // the backend links the name to the product when it saves
    }
    final product = existingProduct(found, name, ownProductId: self?.productId);
    if (product == null) return true;
    if (!mounted) return true;
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Product vervangen?'),
        content: Text(replaceQuestion(product.name, _store!.name)),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Nee')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Ja')),
        ],
      ),
    );
    if (yes != true) return false;
    takeProduct(item, product);
    return true;
  }

  Future<void> _add(ShoppingItem item) async {
    final name = item.name.trim();
    if (name.isEmpty) return;
    item.name = name;
    _newItem.clear();
    setState(() => _suggestions = []);
    var newPhoto = false;
    if (item.productId == null) {
      // typed, not a suggestion (REQ-MOB-098): first the store's website for
      // a photo, then the question when the name is already a product
      final twin = sameOnList(_list!.items, name);
      if (twin != null) {
        _tell(onListText(twin.name));
        _newItem.text = name;
        return;
      }
      if (_store!.hasSearch) {
        final photo = await _photoFromWeb(name);
        if (photo != null) {
          item.photoId = photo.$1;
          item.photoUrl = photo.$2;
          newPhoto = true;
        }
      }
      if (!await _checkProduct(item, name)) {
        _newItem.text = name; // 'Nee': change the name first
        return;
      }
    }
    if (!mounted) return;
    setState(() => _list!.items.add(item));
    _showLast();
    final saved = await _save();
    _showLast();
    // The new item shows in the list; only a newly chosen photo that replaces
    // an existing product's photo is told (REQ-MOB-098).
    if (saved && newPhoto && item.productId != null) _photoNotice(item);
  }

  /// Scrolls to the end of the list, where a new item is (REQ-MOB-098).
  void _showLast() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_scroll.hasClients) return;
      _scroll.animateTo(_scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 300), curve: Curves.easeOut);
    });
  }

  void _choose(ShoppingItem s) => _add(ShoppingItem(
      productId: s.productId,
      name: s.name,
      photoId: s.photoId,
      photoUrl: s.photoUrl));

  /// The store's products for the typed text, as a dropdown under the field:
  /// each row adds its product with one tap (REQ-MOB-098).
  Widget _suggestionMenu(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final typed = _newItem.text.trim().toLowerCase();
    return TextFieldTapRegion(
      child: Material(
        elevation: 8,
        color: scheme.surfaceContainerHigh,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(12),
          side: BorderSide(color: scheme.primary, width: 1.5),
        ),
        clipBehavior: Clip.antiAlias,
        // at most five rows and no scrolling, so a touch on a row is a choice
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (final (i, s) in _suggestions.take(5).indexed) ...[
              if (i > 0) const Divider(height: 1),
              InkWell(
                // on touch-down, so a keyboard that closes can't eat the tap
                onTapDown: (_) => _choose(s),
                onTap: () {},
                child: Padding(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  child: Row(children: [
                    ShoppingPhoto(url: s.photoUrl, size: 44),
                    const SizedBox(width: 12),
                    Expanded(child: _matchText(context, s.name, typed)),
                    Icon(Icons.add_circle, color: scheme.primary, size: 30),
                  ]),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  /// The name with the typed part in bold.
  Widget _matchText(BuildContext context, String name, String typed) {
    final style = Theme.of(context).textTheme.titleMedium;
    final at = typed.isEmpty ? -1 : name.toLowerCase().indexOf(typed);
    if (at < 0) return Text(name, style: style);
    return Text.rich(
      TextSpan(style: style, children: [
        TextSpan(text: name.substring(0, at)),
        TextSpan(
            text: name.substring(at, at + typed.length),
            style: const TextStyle(fontWeight: FontWeight.bold)),
        TextSpan(text: name.substring(at + typed.length)),
      ]),
    );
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

  /// Tapping an item (REQ-MOB-098): its photo, name and note, with
  /// 'Product bewerken' and 'Verwijderen uit boodschappenlijst'.
  Future<void> _openItem(ShoppingItem item) async {
    while (true) {
      if (!mounted) return;
      final choice = await showModalBottomSheet<String>(
        context: context,
        builder: (ctx) => Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(children: [
                ShoppingPhoto(url: item.photoUrl, size: 72),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(item.name,
                          style: Theme.of(ctx).textTheme.titleMedium),
                      if (item.note.isNotEmpty) Text(item.note),
                      Text('Aantal: ${item.quantity}'),
                    ],
                  ),
                ),
              ]),
              const SizedBox(height: 16),
              FilledButton.icon(
                icon: const Icon(Icons.edit),
                label: const Text('Product bewerken'),
                onPressed: () => Navigator.pop(ctx, 'edit'),
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                icon: const Icon(Icons.remove_shopping_cart),
                label: const Text('Verwijderen uit boodschappenlijst'),
                onPressed: () => Navigator.pop(ctx, 'remove'),
              ),
            ],
          ),
        ),
      );
      if (choice == 'remove') {
        // only off this list: the product stays in the store (REQ-BE-199)
        setState(() => _list!.items.remove(item));
        await _save();
        return;
      }
      if (choice != 'edit') return;
      if (await _editItem(item)) return;
    }
  }

  /// 'Product bewerken'; false after 'Terug'.
  Future<bool> _editItem(ShoppingItem item) async {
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
            const SizedBox(height: 8),
            Row(children: [
              Expanded(
                child: OutlinedButton.icon(
                  icon: const Icon(Icons.arrow_back),
                  label: const Text('Terug'),
                  onPressed: () => Navigator.pop(ctx, 'back'),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: FilledButton(
                    onPressed: () => Navigator.pop(ctx, 'save'),
                    child: const Text('Opslaan')),
              ),
            ]),
          ],
        ),
      ),
    );
    if (action == 'back') return false;
    if (action == null) return true;
    final newName = name.text.trim();
    if (newName.isNotEmpty &&
        newName.toLowerCase() != item.name.trim().toLowerCase()) {
      // renaming to an existing product asks first; 'Nee' saves nothing
      final probe = ShoppingItem(
          name: newName, photoId: item.photoId, photoUrl: item.photoUrl);
      if (!await _checkProduct(probe, newName, self: item)) return true;
      item.productId = probe.productId;
      item.name = probe.name;
      item.photoId = probe.photoId;
      item.photoUrl = probe.photoUrl;
    } else if (newName.isNotEmpty) {
      item.name = newName;
    }
    item.note = note.text.trim();
    switch (action) {
      case 'web':
        final photo = await _photoFromWeb(item.name);
        if (photo == null) {
          await _save();
          return true;
        }
        item.photoId = photo.$1;
        item.photoUrl = photo.$2;
      case 'camera':
        await _photoFromPicker(item, ImageSource.camera);
        return true;
      case 'gallery':
        await _photoFromPicker(item, ImageSource.gallery);
        return true;
      case 'nophoto':
        item.photoId = null;
        item.photoUrl = null;
      default:
        await _save();
        return true;
    }
    if (await _save()) _photoNotice(item);
    return true;
  }

  /// The photo belongs to the product, in every list (REQ-MOB-098).
  void _photoNotice(ShoppingItem item) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(photoNoticeText(item.name))));
  }

  /// 'Foto zoeken bij <winkel>' (REQ-MOB-097): the photo stored for the
  /// chosen image, or null after 'Sluiten' or when it failed.
  Future<(int, String)?> _photoFromWeb(String query) async {
    final picked = await Navigator.of(context).push<PickedImage>(
      MaterialPageRoute(
          builder: (_) => StoreWebScreen(store: _store!, query: query)),
    );
    if (picked == null || !mounted) return null;
    setState(() => _busy = true);
    try {
      // The app downloads the image; only the image goes to the backend (REQ-BE-194)
      final resp = await Dio()
          .get<List<int>>(
            picked.url,
            options: Options(responseType: ResponseType.bytes, headers: {
              'User-Agent':
                  'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36',
            }),
          )
          .timeout(photoTimeout);
      return await ShoppingApi.instance
          .uploadPhoto(_list!.store, Uint8List.fromList(resp.data!),
              sourceUrl: picked.url)
          .timeout(photoTimeout);
    } catch (e) {
      _tell('De foto ophalen is mislukt: ${_message(e)}');
      return null;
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
      final (id, url) = await ShoppingApi.instance
          .uploadPhoto(_list!.store, await file.readAsBytes(),
              filename: file.name)
          .timeout(photoTimeout);
      item.photoId = id;
      item.photoUrl = url;
      if (await _save()) _photoNotice(item);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(e is TimeoutException
                ? 'De foto opslaan is mislukt: het duurde te lang'
                : _message(e))));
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
                Expanded(
                  child: Stack(children: [
                    Positioned.fill(
                      child: list.items.isEmpty
                          ? const Center(child: Text('Nog geen artikelen.'))
                          : ReorderableListView.builder(
                              scrollController: _scroll,
                              itemCount: list.items.length,
                              onReorder: (from, to) {
                                setState(() {
                                  if (to > from) to -= 1;
                                  list.items
                                      .insert(to, list.items.removeAt(from));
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
                                    contentPadding: const EdgeInsets.symmetric(
                                        horizontal: 16, vertical: 4),
                                    leading: ShoppingPhoto(url: item.photoUrl),
                                    title: Text(item.name),
                                    subtitle: item.note.isEmpty
                                        ? null
                                        : Text(item.note),
                                    onTap: () => _openItem(item),
                                    trailing: Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        IconButton(
                                          icon: const Icon(Icons.remove),
                                          onPressed: item.quantity <= 1
                                              ? null
                                              : () {
                                                  setState(
                                                      () => item.quantity--);
                                                  _save();
                                                },
                                        ),
                                        Text('${item.quantity}',
                                            style: Theme.of(context)
                                                .textTheme
                                                .titleMedium),
                                        IconButton(
                                          icon: const Icon(Icons.add),
                                          onPressed: item.quantity >= 99
                                              ? null
                                              : () {
                                                  setState(
                                                      () => item.quantity++);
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
                    if (_suggestions.isNotEmpty)
                      Positioned(
                        top: 0,
                        left: 12,
                        right: 12,
                        child: _suggestionMenu(context),
                      ),
                  ]),
                ),
              ],
            ),
    );
  }
}
