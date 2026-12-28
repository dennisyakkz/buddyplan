import 'dart:typed_data';

import 'package:dio/dio.dart';

import '../core/api_client.dart';
import 'shopping.dart';

/// The shopping endpoints (REQ-BE-190 .. 195).
class ShoppingApi {
  ShoppingApi._();
  static final ShoppingApi instance = ShoppingApi._();

  Dio get _dio => ApiClient.instance.dio;

  Future<List<Store>> stores() async {
    final resp = await _dio.get('/api/shopping/stores');
    return (resp.data as List)
        .map((e) => Store.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<List<ShoppingList>> lists() async {
    final resp = await _dio.get('/api/shopping/lists');
    return (resp.data as List)
        .map((e) => ShoppingList.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<ShoppingList> list(int id) async {
    final resp = await _dio.get('/api/shopping/lists/$id');
    return ShoppingList.fromJson(resp.data as Map<String, dynamic>);
  }

  Future<ShoppingList> create(String name, String store) async {
    final resp = await _dio.post('/api/shopping/lists',
        data: {'name': name, 'store': store, 'items': []});
    return ShoppingList.fromJson(resp.data as Map<String, dynamic>);
  }

  Future<ShoppingList> update(int id,
      {String? name, bool? favourite, List<ShoppingItem>? items}) async {
    final resp = await _dio.put('/api/shopping/lists/$id', data: {
      if (name != null) 'name': name,
      if (favourite != null) 'favourite': favourite,
      if (items != null) 'items': items.map((i) => i.toApi()).toList(),
    });
    return ShoppingList.fromJson(resp.data as Map<String, dynamic>);
  }

  Future<ShoppingList> copy(int id) async {
    final resp = await _dio.post('/api/shopping/lists/$id/copy');
    return ShoppingList.fromJson(resp.data as Map<String, dynamic>);
  }

  Future<void> delete(int id) async {
    await _dio.delete('/api/shopping/lists/$id');
  }

  Future<List<ShoppingItem>> suggestions(String store, String text,
      {int? listId}) async {
    final resp = await _dio.get('/api/shopping/suggestions', queryParameters: {
      'store': store,
      'q': text,
      if (listId != null) 'list_id': listId,
    });
    return (resp.data as List)
        .map((e) => ShoppingItem(
              productId: (e as Map<String, dynamic>)['product_id'] as int?,
              name: e['name'] as String,
              photoId: e['photo_id'] as int?,
              photoUrl: e['photo_url'] as String?,
            ))
        .toList();
  }

  /// Sends a photo to the photo store; returns (id, url) (REQ-BE-194).
  Future<(int, String)> uploadPhoto(String store, Uint8List bytes,
      {String? sourceUrl, String filename = 'foto.jpg'}) async {
    final form = FormData.fromMap({
      'store': store,
      if (sourceUrl != null) 'source_url': sourceUrl,
      'file': MultipartFile.fromBytes(bytes, filename: filename),
    });
    final resp = await _dio.post('/api/shopping/photos',
        data: form, options: Options(contentType: 'multipart/form-data'));
    final data = resp.data as Map<String, dynamic>;
    return (data['id'] as int, data['url'] as String);
  }

  Future<ShoppingTaskView> taskView(int taskId, String date) async {
    final resp = await _dio
        .get('/api/shopping/tasks/$taskId', queryParameters: {'date': date});
    return ShoppingTaskView.fromJson(resp.data as Map<String, dynamic>);
  }

  Future<ShoppingTaskView> mark(
      int taskId, int itemId, String date, String? state) async {
    final resp = await _dio.put('/api/shopping/tasks/$taskId/items/$itemId',
        queryParameters: {'date': date}, data: {'state': state});
    return ShoppingTaskView.fromJson(resp.data as Map<String, dynamic>);
  }

  Future<void> setTaskList(int taskId, int? listId) async {
    final task = await ApiClient.instance.fetchTaskDetail(taskId);
    await ApiClient.instance.updateTask(taskId, {
      'title': task['title'],
      'description': task['description'] ?? '',
      'icon': task['icon'] ?? 'default',
      'repeat_type': task['repeat_type'] ?? 'once',
      'repeat_weekdays': task['repeat_weekdays'] ?? [],
      'anchor_date': task['anchor_date'],
      'end_date': task['end_date'],
      'sort_order': task['sort_order'] ?? 0,
      'shopping_list_id': listId,
    });
  }
}
