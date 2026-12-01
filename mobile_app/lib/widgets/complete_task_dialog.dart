import 'package:flutter/material.dart';
import '../models/task_item.dart';

/// 'Taak afmelden?' before a task is marked as done (REQ-MOB-021).
Future<bool> confirmCompleteTask(BuildContext context, TaskItem task) async {
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: const Text('Taak afmelden?'),
      content: Text(task.title),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(ctx, false),
          child: const Text('Annuleren'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(ctx, true),
          child: const Text('Afmelden'),
        ),
      ],
    ),
  );
  return ok == true;
}

/// What the app shows right after completing, before the server answered:
/// waiting for approval when the task needs it, otherwise done (REQ-MOB-021).
TaskItem completedOptimistically(TaskItem task) => task.needsApproval
    ? task.copyWith(waitingForApproval: true)
    : task.copyWith(completed: true);
