// REQ-MOB-093, REQ-MOB-094, REQ-MOB-096, REQ-MOB-097, REQ-MOB-098: shopping
// list texts, order, the slideshow's next item, stores and products.
import 'package:buddyplan_mobile/models/task_item.dart';
import 'package:buddyplan_mobile/shopping/shopping.dart';
import 'package:flutter_test/flutter_test.dart';

ShoppingItem item(String name, [String? mark]) =>
    ShoppingItem(id: name.hashCode, name: name, mark: mark);

ShoppingTaskView view(String display, List<ShoppingItem> items) =>
    ShoppingTaskView.fromJson({
      'task_id': 1,
      'title': 'Boodschappen doen',
      'person_id': 2,
      'date': '2026-12-28',
      'display': display,
      'can_mark': true,
      'list': {
        'id': 3,
        'name': 'Weekend',
        'store': 'ah',
        'store_name': 'Albert Heijn'
      },
      'items': items.map((i) => i.toJson()).toList(),
    });

void main() {
  test('open count text', () {
    expect(openCountText(1), 'Nog 1 artikel');
    expect(openCountText(3), 'Nog 3 artikelen');
    expect(openCountText(0), 'Nog 0 artikelen');
    expect(quantityText(2), '2×');
  });

  test('marked items last', () {
    final items = [
      item('Melk', 'picked'),
      item('Brood'),
      item('Kaas', 'missing'),
      item('Thee')
    ];
    expect(displayOrder(items).map((i) => i.name),
        ['Brood', 'Thee', 'Melk', 'Kaas']);
  });

  test('next open item', () {
    final items = [
      item('Melk'),
      item('Brood', 'picked'),
      item('Kaas'),
      item('Thee', 'picked')
    ];
    expect(nextOpenIndex(items, 0), 2); // skips the picked bread
    expect(nextOpenIndex(items, 2), 0); // goes round
    items[0].mark = 'missing';
    items[2].mark = 'picked';
    expect(nextOpenIndex(items, 2), isNull);
  });

  test('position text', () {
    expect(positionText(0, 8), '1 van 8');
    expect(positionText(7, 8), '8 van 8');
  });

  test('all done', () {
    final v =
        view('photos', [item('Melk', 'picked'), item('Brood', 'missing')]);
    expect(v.openCount, 0);
    expect(v.photos, isTrue);
  });

  test('view by role', () {
    // the backend decides by the role of the task's person (REQ-BE-192)
    expect(view('photos', [item('Melk')]).photos, isTrue);
    expect(view('checklist', [item('Melk')]).photos, isFalse);
    final round = ShoppingTaskView.fromJson(
        view('checklist', [item('Melk', 'picked')]).toJson());
    expect(round.items.single.mark, 'picked');
    expect(round.storeName, 'Albert Heijn');
  });

  test('checklist counter', () {
    final v = view('checklist', [item('Melk', 'picked'), item('Brood')]);
    expect(checklistCounter(v.openCount), 'Nog 1');
  });

  test('shopping task fields', () {
    final t = TaskItem.fromJson({
      'id': '5',
      'title': 'Boodschappen doen',
      'person_id': 2,
      'date': '2026-12-28',
      'shopping_list_id': 3,
      'shopping_open': 4,
      'created_by_id': 1,
    });
    expect(t.isShopping, isTrue);
    expect(t.shoppingOpen, 4);
    expect(TaskItem.fromJson(t.toJson()).createdById, 1);
  });

  test('largest image from srcset', () {
    expect(largestImage('a.png', null), 'a.png');
    expect(largestImage('a.png', 'small.png 200w, big.png 800w, mid.png 400w'),
        'big.png');
    expect(largestImage('a.png', 'one.png 1x, two.png 2x'), 'two.png');
    expect(
        largestImage('a.png',
            'https://x.org/p.png?width=400&height=400 400w, https://x.org/p.png?width=1600 1600w'),
        'https://x.org/p.png?width=1600');
  });

  test('store search address', () {
    const store = Store(
        id: 'ah',
        name: 'Albert Heijn',
        searchUrl: 'https://www.ah.nl/zoeken?query={q}');
    expect(store.searchFor('halfvolle melk'),
        'https://www.ah.nl/zoeken?query=halfvolle+melk');
    expect(const Store(id: 'other', name: 'Andere winkel').hasSearch, isFalse);
  });

  test('store with logo', () {
    final store = Store.fromJson({
      'id': 's1a2b3c4',
      'name': 'Winkel',
      'search_url': null,
      'logo_url': '/api/shopping/photos/logo.png',
    });
    expect(store.logoUrl, '/api/shopping/photos/logo.png');
    expect(store.hasSearch, isFalse);
  });

  test('item sends its product', () {
    final i = ShoppingItem.fromJson(
        {'id': 3, 'product_id': 7, 'name': 'Melk', 'photo_id': 2});
    expect(i.toApi()['product_id'], 7);
    expect(i.toApi()['photo_id'], 2);
  });

  test('suggestions leave out the list', () {
    final found = [item('Melk'), item('Halfvolle melk'), item('Melkpoeder')];
    final open = openSuggestions(found, [item('melk '), item('Brood')]);
    expect(open.map((i) => i.name), ['Halfvolle melk', 'Melkpoeder']);
  });

  test('photo notice', () {
    expect(
        photoNoticeText('Melk'), 'De foto verandert in alle lijstjes met Melk');
  });

  test('product already on the list', () {
    final melk = item('Melk');
    final list = [melk, item('Brood')];
    expect(sameOnList(list, ' melk')?.name, 'Melk');
    expect(sameOnList(list, 'Melk', self: melk), isNull);
    expect(sameOnList(list, 'Kaas'), isNull);
    expect(onListText('Melk'), 'Melk staat al op deze lijst');
  });

  test('existing product asks to replace', () {
    final found = [
      ShoppingItem(productId: 4, name: 'Melk', photoId: 9, photoUrl: '/m'),
      ShoppingItem(productId: 5, name: 'Melkpoeder'),
    ];
    expect(existingProduct(found, 'melk')?.productId, 4);
    expect(existingProduct(found, 'Melk', ownProductId: 4), isNull);
    expect(existingProduct(found, 'Mel'), isNull);
    expect(replaceQuestion('Melk', 'Winkel'),
        'Melk staat al bij Winkel. Wil je het product vervangen?');
  });

  test('replacing gives the product the photo', () {
    final product =
        ShoppingItem(productId: 4, name: 'Melk', photoId: 9, photoUrl: '/m');
    final withPhoto = ShoppingItem(name: 'melk', photoId: 2, photoUrl: '/n');
    takeProduct(withPhoto, product);
    expect((withPhoto.productId, withPhoto.name, withPhoto.photoId),
        (4, 'Melk', 2));
    final without = ShoppingItem(name: 'melk');
    takeProduct(without, product);
    expect((without.photoId, without.photoUrl), (9, '/m'));
  });
}
