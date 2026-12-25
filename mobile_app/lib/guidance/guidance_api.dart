import 'package:dio/dio.dart';

import '../core/api_client.dart';
import 'guidance.dart';

/// The backend's task guidance API (REQ-BE-182, REQ-BE-187); a fake in tests.
abstract class GuidanceApi {
  Future<GuidanceView> fetch();
  Future<Map<String, dynamic>> act(int taskId, String action, String? date);
  Future<GuidanceAlert> alert(int id);
  Future<void> opened(int id);

  /// Throws [AlertTakenException] when someone else answered first.
  Future<void> answer(int id, String answer, {String? time});
}

class AlertTakenException implements Exception {
  final String message;
  AlertTakenException(this.message);
}

class HttpGuidanceApi implements GuidanceApi {
  Dio get _dio => ApiClient.instance.dio;

  @override
  Future<GuidanceView> fetch() async {
    final resp = await _dio.get('/api/guidance');
    return GuidanceView.fromJson(resp.data as Map<String, dynamic>);
  }

  @override
  Future<Map<String, dynamic>> act(
      int taskId, String action, String? date) async {
    final resp = await _dio.post('/api/guidance/$taskId/$action',
        queryParameters: {if (date != null) 'date': date});
    return resp.data as Map<String, dynamic>;
  }

  @override
  Future<GuidanceAlert> alert(int id) async {
    final resp = await _dio.get('/api/guidance/alerts/$id');
    return GuidanceAlert.fromJson(resp.data as Map<String, dynamic>);
  }

  @override
  Future<void> opened(int id) async {
    await _dio.post('/api/guidance/alerts/$id/opened');
  }

  @override
  Future<void> answer(int id, String answer, {String? time}) async {
    try {
      await _dio.post('/api/guidance/alerts/$id/answer',
          data: {'answer': answer, 'time': time});
    } on DioException catch (e) {
      if (e.response?.statusCode == 409) {
        final data = e.response?.data;
        throw AlertTakenException(
            data is Map ? '${data['detail']}' : 'Al afgehandeld');
      }
      rethrow;
    }
  }
}
