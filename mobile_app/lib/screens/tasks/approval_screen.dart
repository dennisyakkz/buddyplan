import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';
import '../../providers/approval_provider.dart';
import '../../providers/ai_provider.dart';
import '../../ui/material_task_icon.dart';

/// Approve or reject a reported task (REQ-MOB-061).
class ApprovalScreen extends ConsumerStatefulWidget {
  final int taskId;
  final String date;

  const ApprovalScreen({super.key, required this.taskId, required this.date});

  @override
  ConsumerState<ApprovalScreen> createState() => _ApprovalScreenState();
}

class _ApprovalScreenState extends ConsumerState<ApprovalScreen> {
  ApprovalScreenState _state = const ApprovalScreenState(isLoading: true);

  ApprovalScreenController get _controller =>
      ref.read(approvalScreenControllerProvider);

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _state = const ApprovalScreenState(isLoading: true));
    final loaded = await _controller.load(widget.taskId, widget.date);
    if (mounted) setState(() => _state = loaded);
  }

  Future<void> _decide(bool approve) async {
    setState(() => _state =
        ApprovalScreenState(approval: _state.approval, isDeciding: true));
    final result = await _controller.decide(_state, approve);
    if (!mounted) return;
    setState(() => _state = result);
    if (result.done != null) {
      ref.read(dataRefreshProvider.notifier).bump();
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(result.done!)));
      ref.read(mainTabRequestProvider.notifier).show(tasksTabIndex);
      Navigator.of(context).popUntil((route) => route.isFirst);
    }
  }

  @override
  Widget build(BuildContext context) {
    final approval = _state.approval;
    return Scaffold(
      appBar: AppBar(title: const Text('Taak bevestigen')),
      body: _state.isLoading
          ? const Center(child: CircularProgressIndicator())
          : Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (approval != null) ...[
                    MaterialTaskIcon(iconId: approval.icon, size: 56),
                    const SizedBox(height: 16),
                    Text(
                      approval.text,
                      textAlign: TextAlign.center,
                      style: Theme.of(context).textTheme.titleLarge,
                    ),
                    const SizedBox(height: 8),
                    Text(
                      _when(approval),
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Theme.of(context).hintColor),
                    ),
                    const SizedBox(height: 24),
                  ],
                  if (approval?.message != null)
                    _Notice(text: approval!.message!),
                  if (_state.error != null) ...[
                    _Notice(text: _state.error!, isError: true),
                    const SizedBox(height: 12),
                    Center(
                      child: OutlinedButton(
                        onPressed: _load,
                        child: const Text('Opnieuw'),
                      ),
                    ),
                  ],
                  if (_state.showButtons || _state.isDeciding) ...[
                    FilledButton.icon(
                      onPressed: _state.isDeciding ? null : () => _decide(true),
                      icon: const Icon(Icons.check),
                      label: const Text('Bevestigen'),
                    ),
                    const SizedBox(height: 12),
                    OutlinedButton.icon(
                      onPressed:
                          _state.isDeciding ? null : () => _decide(false),
                      icon: const Icon(Icons.close),
                      label: const Text('Afwijzen'),
                    ),
                  ],
                ],
              ),
            ),
    );
  }

  String _when(TaskApproval approval) {
    final day = DateFormat('EEEE d MMMM', 'nl_NL').format(approval.date);
    final reported = approval.reportedAt;
    if (reported == null) return day;
    return '$day · gemeld om ${DateFormat('HH:mm').format(reported)}';
  }
}

class _Notice extends StatelessWidget {
  final String text;
  final bool isError;

  const _Notice({required this.text, this.isError = false});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isError ? scheme.errorContainer : scheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Text(
        text,
        textAlign: TextAlign.center,
        style: TextStyle(
            color: isError ? scheme.onErrorContainer : scheme.onSurface),
      ),
    );
  }
}

/// The occurrences waiting for the user's approval (REQ-MOB-062).
class WaitingApprovalsScreen extends ConsumerWidget {
  const WaitingApprovalsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final approvals = ref.watch(waitingApprovalsProvider);
    return Scaffold(
      appBar: AppBar(title: const Text('Wacht op bevestiging')),
      body: RefreshIndicator(
        onRefresh: () => ref.read(waitingApprovalsProvider.notifier).refresh(),
        child: approvals.isEmpty
            ? ListView(children: const [
                SizedBox(height: 120),
                Center(child: Text('Er wachten geen taken op bevestiging.')),
              ])
            : ListView(
                children: [
                  for (final a in approvals)
                    ListTile(
                      leading: MaterialTaskIcon(iconId: a.icon, size: 28),
                      title: Text(a.title),
                      subtitle: Text(
                          '${a.personName} · ${DateFormat('EEE d MMM', 'nl_NL').format(a.date)}'),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => Navigator.of(context).push(MaterialPageRoute(
                        builder: (_) =>
                            ApprovalScreen(taskId: a.taskId, date: a.dateIso),
                      )),
                    ),
                ],
              ),
      ),
    );
  }
}
