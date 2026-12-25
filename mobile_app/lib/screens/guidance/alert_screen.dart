import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../guidance/guidance.dart';
import '../../guidance/guidance_api.dart';
import '../../providers/guidance_provider.dart';

/// REQ-MOB-081: a caregiver's notification of 'Lukt niet' or 'nog niet gedaan',
/// with the answers, or who picked it up first.
class AlertScreen extends ConsumerStatefulWidget {
  final int alertId;
  const AlertScreen({super.key, required this.alertId});

  @override
  ConsumerState<AlertScreen> createState() => _AlertScreenState();
}

class _AlertScreenState extends ConsumerState<AlertScreen> {
  GuidanceAlert? _alert;
  String? _error;
  String? _done;
  bool _busy = false;
  late String _time = defaultAgainTime(DateTime.now());

  GuidanceApi get _api => ref.read(guidanceApiProvider);

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final alert = await _api.alert(widget.alertId);
      if (!mounted) return;
      setState(() => _alert = alert);
      if (alert.answer == null) await _api.opened(widget.alertId);
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Deze melding kon niet worden geladen.');
      }
    }
  }

  Future<void> _answer(String answer) async {
    setState(() => _busy = true);
    try {
      await _api.answer(widget.alertId, answer,
          time: answer == 'later' ? _time : null);
      if (!mounted) return;
      setState(() => _done = 'Verstuurd');
    } on AlertTakenException {
      await _load(); // shows who picked it up
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Dat lukte niet, probeer het nog eens');
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pickTime() async {
    final parts = _time.split(':');
    final picked = await showTimePicker(
      context: context,
      initialTime:
          TimeOfDay(hour: int.parse(parts[0]), minute: int.parse(parts[1])),
    );
    if (picked != null) {
      setState(() => _time =
          '${picked.hour.toString().padLeft(2, '0')}:${picked.minute.toString().padLeft(2, '0')}');
    }
  }

  @override
  Widget build(BuildContext context) {
    final alert = _alert;
    return Scaffold(
      appBar: AppBar(title: Text(alert?.title ?? 'Melding')),
      body: Padding(
        padding: const EdgeInsets.all(20),
        child: alert == null
            ? Center(
                child: _error != null
                    ? Text(_error!)
                    : const CircularProgressIndicator())
            : Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(alert.body, style: const TextStyle(fontSize: 20)),
                  const SizedBox(height: 24),
                  if (alert.handledText != null)
                    Text(alert.handledText!,
                        key: const Key('alert-handled'),
                        style: const TextStyle(
                            fontSize: 18, fontWeight: FontWeight.bold))
                  else if (_done != null)
                    Text(_done!, style: const TextStyle(fontSize: 18))
                  else ...[
                    for (final a in alert.answers)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 10),
                        child: a.answer == 'later'
                            ? Row(children: [
                                Expanded(
                                  child: FilledButton(
                                    key: const Key('alert-later'),
                                    onPressed:
                                        _busy ? null : () => _answer('later'),
                                    child: Text('${a.label} om $_time'),
                                  ),
                                ),
                                IconButton(
                                    tooltip: 'Tijd kiezen',
                                    onPressed: _pickTime,
                                    icon: const Icon(Icons.schedule)),
                              ])
                            : OutlinedButton(
                                key: Key('alert-${a.answer}'),
                                onPressed:
                                    _busy ? null : () => _answer(a.answer),
                                child: Text(a.label),
                              ),
                      ),
                  ],
                  if (_error != null) Text(_error!),
                ],
              ),
      ),
    );
  }
}
