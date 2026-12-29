/// Shopping lists and shopping tasks (REQ-BE-190 .. 197, REQ-MOB-092 .. 098):
/// the data the app gets and the rules it shows them by, kept free of Flutter
/// so they can be tested.
library;

class Store {
  final String id;
  final String name;

  /// The search page with `{q}` for the search text; null for a store
  /// without one, such as 'Andere winkel' (REQ-BE-193).
  final String? searchUrl;

  /// The store's logo in the photo store, if it has one.
  final String? logoUrl;

  const Store(
      {required this.id, required this.name, this.searchUrl, this.logoUrl});

  factory Store.fromJson(Map<String, dynamic> json) => Store(
        id: json['id'] as String,
        name: json['name'] as String,
        searchUrl: json['search_url'] as String?,
        logoUrl: json['logo_url'] as String?,
      );

  bool get hasSearch => searchUrl != null;

  String searchFor(String text) =>
      searchUrl!.replaceAll('{q}', Uri.encodeQueryComponent(text.trim()));
}

class ShoppingItem {
  final int? id;

  /// The store's product this item is (REQ-BE-198); the name decides it.
  int? productId;
  String name;
  int quantity;
  String note;
  int? photoId;
  String? photoUrl;

  /// 'picked', 'missing' or null, in a shopping task (REQ-BE-192).
  String? mark;

  ShoppingItem({
    this.id,
    this.productId,
    required this.name,
    this.quantity = 1,
    this.note = '',
    this.photoId,
    this.photoUrl,
    this.mark,
  });

  factory ShoppingItem.fromJson(Map<String, dynamic> json) => ShoppingItem(
        id: json['id'] as int?,
        productId: json['product_id'] as int?,
        name: json['name'] as String,
        quantity: (json['quantity'] as int?) ?? 1,
        note: (json['note'] as String?) ?? '',
        photoId: json['photo_id'] as int?,
        photoUrl: json['photo_url'] as String?,
        mark: json['mark'] as String?,
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'product_id': productId,
        'name': name,
        'quantity': quantity,
        'note': note,
        'photo_id': photoId,
        'photo_url': photoUrl,
        'mark': mark,
      };

  /// What the list update sends (REQ-BE-190).
  Map<String, dynamic> toApi() => {
        'id': id,
        'product_id': productId,
        'name': name,
        'quantity': quantity,
        'note': note,
        'photo_id': photoId,
      };

  bool get isOpen => mark == null;
}

class ShoppingListTask {
  final int id;
  final String title;
  final String? personName;

  const ShoppingListTask(
      {required this.id, required this.title, this.personName});

  factory ShoppingListTask.fromJson(Map<String, dynamic> json) =>
      ShoppingListTask(
        id: json['id'] as int,
        title: json['title'] as String,
        personName: json['person_name'] as String?,
      );
}

class ShoppingList {
  final int id;
  String name;
  final String store;
  final String storeName;
  bool favourite;
  final List<ShoppingItem> items;
  final int itemCount;
  final List<ShoppingListTask> tasks;

  ShoppingList({
    required this.id,
    required this.name,
    required this.store,
    required this.storeName,
    required this.favourite,
    required this.items,
    required this.itemCount,
    required this.tasks,
  });

  factory ShoppingList.fromJson(Map<String, dynamic> json) {
    final items = ((json['items'] as List?) ?? [])
        .map((e) => ShoppingItem.fromJson(e as Map<String, dynamic>))
        .toList();
    return ShoppingList(
      id: json['id'] as int,
      name: json['name'] as String,
      store: json['store'] as String,
      storeName: (json['store_name'] as String?) ?? json['store'] as String,
      favourite: (json['favourite'] as bool?) ?? false,
      items: items,
      itemCount: (json['item_count'] as int?) ?? items.length,
      tasks: ((json['tasks'] as List?) ?? [])
          .map((e) => ShoppingListTask.fromJson(e as Map<String, dynamic>))
          .toList(),
    );
  }
}

/// A shopping task on one date, as the person sees it (REQ-BE-192).
class ShoppingTaskView {
  final int taskId;
  final String title;
  final int? personId;
  final String date;

  /// 'photos' for a supported person (REQ-MOB-093), else 'checklist' (REQ-MOB-096).
  final String display;
  final bool canMark;
  final int listId;
  final String listName;
  final String store;
  final String storeName;
  final List<ShoppingItem> items;

  ShoppingTaskView({
    required this.taskId,
    required this.title,
    required this.personId,
    required this.date,
    required this.display,
    required this.canMark,
    required this.listId,
    required this.listName,
    required this.store,
    required this.storeName,
    required this.items,
  });

  factory ShoppingTaskView.fromJson(Map<String, dynamic> json) {
    final list = json['list'] as Map<String, dynamic>;
    return ShoppingTaskView(
      taskId: json['task_id'] as int,
      title: json['title'] as String,
      personId: json['person_id'] as int?,
      date: json['date'] as String,
      display: json['display'] as String,
      canMark: (json['can_mark'] as bool?) ?? false,
      listId: list['id'] as int,
      listName: list['name'] as String,
      store: list['store'] as String,
      storeName: (list['store_name'] as String?) ?? list['store'] as String,
      items: ((json['items'] as List?) ?? [])
          .map((e) => ShoppingItem.fromJson(e as Map<String, dynamic>))
          .toList(),
    );
  }

  Map<String, dynamic> toJson() => {
        'task_id': taskId,
        'title': title,
        'person_id': personId,
        'date': date,
        'display': display,
        'can_mark': canMark,
        'list': {
          'id': listId,
          'name': listName,
          'store': store,
          'store_name': storeName,
        },
        'items': items.map((i) => i.toJson()).toList(),
        'open_count': openCount,
      };

  bool get photos => display == 'photos';
  int get openCount => items.where((i) => i.isOpen).length;
}

// --- texts and order (REQ-MOB-093, REQ-MOB-094, REQ-MOB-096) ---------------

/// 'Nog 1 artikel' or 'Nog <X> artikelen'.
String openCountText(int open) =>
    open == 1 ? 'Nog 1 artikel' : 'Nog $open artikelen';

/// The small counter of the checklist.
String checklistCounter(int open) => 'Nog $open';

/// '<i> van <n>' in the slideshow, i counted from 1.
String positionText(int index, int count) => '${index + 1} van $count';

String quantityText(int quantity) => '$quantity×';

/// Open items in list order first, then the marked ones, also in list order.
List<ShoppingItem> displayOrder(List<ShoppingItem> items) => [
      ...items.where((i) => i.isOpen),
      ...items.where((i) => !i.isOpen),
    ];

/// The next open item after [from] in [items], going round; null when none is open.
int? nextOpenIndex(List<ShoppingItem> items, int from) {
  for (var step = 1; step <= items.length; step++) {
    final i = (from + step) % items.length;
    if (items[i].isOpen) return i;
  }
  return null;
}

/// The largest image a page offers for an <img>: the widest `w` (or highest
/// `x`) entry of its srcset, else its own address (REQ-MOB-097).
String largestImage(String src, String? srcset) {
  if (srcset == null || srcset.trim().isEmpty) return src;
  var best = src;
  var bestSize = -1.0;
  for (final part in srcset.split(RegExp(r',\s+(?=\S)'))) {
    final bits = part.trim().split(RegExp(r'\s+'));
    if (bits.isEmpty || bits.first.isEmpty) continue;
    var size = 1.0;
    if (bits.length > 1) {
      final d = bits[1];
      final n = double.tryParse(d.substring(0, d.length - 1));
      if (n != null && d.endsWith('w')) size = n;
      if (n != null && d.endsWith('x')) {
        size = n * 1000; // never below a w entry
      }
    }
    if (size > bestSize) {
      best = bits.first;
      bestSize = size;
    }
  }
  return best;
}

/// The person a quick task is for when the sheet opens (REQ-MOB-091): the only
/// supported person the caregiver manages; for others themself, when they may
/// manage their own tasks; otherwise nobody yet.
int? quickTaskPerson({
  required List<int> manageableSupported,
  required int? me,
  required bool meManageable,
}) {
  if (manageableSupported.length == 1) return manageableSupported.first;
  if (manageableSupported.isEmpty && me != null && meManageable) return me;
  return null;
}

/// Shown after an item's photo changed: the photo belongs to the product, so
/// every list with it changes too (REQ-MOB-098, REQ-BE-198).
String photoNoticeText(String product) =>
    'De foto verandert in alle lijstjes met $product';

/// The store's known products to suggest for [text], leaving out those already
/// on the list by name, also when not yet saved (REQ-BE-195).
List<ShoppingItem> openSuggestions(
    List<ShoppingItem> found, List<ShoppingItem> onList) {
  final names = {for (final i in onList) i.name.trim().toLowerCase()};
  return [
    for (final s in found)
      if (!names.contains(s.name.trim().toLowerCase())) s
  ];
}

/// Another item on the list with this name (ignoring case): a product is on
/// a list at most once (REQ-BE-190).
ShoppingItem? sameOnList(List<ShoppingItem> items, String name,
    {ShoppingItem? self}) {
  final key = name.trim().toLowerCase();
  for (final i in items) {
    if (!identical(i, self) && i.name.trim().toLowerCase() == key) return i;
  }
  return null;
}

String onListText(String product) => '$product staat al op deze lijst';

/// The existing product of the store with exactly this name (ignoring case),
/// from the suggestions; null when the name is no product yet, or is the
/// item's own product (REQ-BE-198).
ShoppingItem? existingProduct(List<ShoppingItem> found, String name,
    {int? ownProductId}) {
  final key = name.trim().toLowerCase();
  for (final s in found) {
    if (s.name.trim().toLowerCase() == key) {
      return s.productId != null && s.productId == ownProductId ? null : s;
    }
  }
  return null;
}

String replaceQuestion(String product, String store) =>
    '$product staat al bij $store. Wil je het product vervangen?';

/// After 'Ja': the item becomes that product and gives it its photo; without
/// a photo of its own it takes the product's (REQ-BE-198).
void takeProduct(ShoppingItem item, ShoppingItem product) {
  item.productId = product.productId;
  item.name = product.name;
  if (item.photoId == null) {
    item.photoId = product.photoId;
    item.photoUrl = product.photoUrl;
  }
}

/// How long fetching and storing one photo may take before the app gives up
/// with a message instead of loading on (REQ-MOB-097).
const photoTimeout = Duration(seconds: 20);
