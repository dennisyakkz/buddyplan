import 'package:flutter/material.dart';
import '../shopping/shopping.dart';
import '../models/task_item.dart';
import '../ui/buddyplan_colors.dart';
import '../ui/color_palette.dart';
import '../ui/material_task_icon.dart';

class TaskTile extends StatelessWidget {
  final TaskItem task;
  final String? profileColor;
  final VoidCallback? onComplete;
  final VoidCallback? onOpen;
  final bool canComplete;
  final bool dense;

  const TaskTile({
    super.key,
    required this.task,
    this.profileColor,
    this.onComplete,
    this.onOpen,
    this.canComplete = true,
    this.dense = false,
  });

  @override
  Widget build(BuildContext context) {
    final completed = task.completed;
    final accent = ColorPalette.accentColor(context, profileColor);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final scheme = Theme.of(context).colorScheme;
    // REQ-DSH-044: a done task keeps readable text on its done fill, and shows 'done' with a
    // strikethrough and a check, not by fading. Controls use primary: the person's colour is too dark
    // on the dark fills.
    final cardBg = completed
        ? (isDark ? BuddyplanColors.tileDoneDark : BuddyplanColors.tileDone)
        : (isDark ? BuddyplanColors.cardDark : BuddyplanColors.card);
    final borderColor =
        isDark ? BuddyplanColors.borderDark : BuddyplanColors.mutedGray;
    final textColor = scheme.onSurface;
    final subColor = completed ? scheme.onSurface : scheme.onSurfaceVariant;

    final card = Container(
      decoration: BoxDecoration(
        color: cardBg,
        borderRadius: BorderRadius.circular(BuddyplanColors.borderRadius),
        border: Border.all(color: borderColor, width: 1),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            width: 3,
            decoration: BoxDecoration(
              color: accent,
              borderRadius: const BorderRadius.horizontal(
                left: Radius.circular(BuddyplanColors.borderRadius),
              ),
            ),
          ),
          Expanded(
            child: ListTile(
              dense: dense,
              onTap: onOpen,
              contentPadding: EdgeInsets.symmetric(
                horizontal: dense ? 12 : 16,
                vertical: dense ? 0 : 4,
              ),
              leading: MaterialTaskIcon(
                iconId: task.icon,
                size: dense ? 22 : 26,
                color: textColor,
              ),
              title: Text(
                task.title,
                style: TextStyle(
                  color: textColor,
                  fontWeight: FontWeight.w500,
                  decoration: completed ? TextDecoration.lineThrough : null,
                ),
              ),
              subtitle: task.waitingForApproval && !completed
                  ? const _WaitingLabel()
                  : (task.isShopping && !completed && task.shoppingOpen != null)
                      ? Row(
                          children: [
                            Icon(Icons.shopping_basket_outlined,
                                size: 14, color: subColor),
                            const SizedBox(width: 4),
                            Text(openCountText(task.shoppingOpen!),
                                style: TextStyle(color: subColor)),
                          ],
                        )
                      : task.description.isNotEmpty
                          ? Text(
                              task.description,
                              style: TextStyle(
                                color: subColor,
                              ),
                            )
                          : null,
              trailing: completed
                  ? Icon(Icons.check_circle, color: scheme.primary)
                  : task.waitingForApproval
                      ? Tooltip(
                          message: 'Wacht op bevestiging',
                          child: Icon(Icons.hourglass_top,
                              color: scheme.onSurfaceVariant),
                        )
                      : (canComplete && onComplete != null)
                          ? IconButton(
                              icon: Icon(
                                Icons.radio_button_unchecked,
                                color: scheme.primary,
                              ),
                              onPressed: onComplete,
                              tooltip: 'Markeer als gedaan',
                            )
                          : null,
            ),
          ),
        ],
      ),
    );

    return Padding(
      padding: EdgeInsets.symmetric(
        horizontal: dense ? 8 : 12,
        vertical: dense ? 2 : 4,
      ),
      child: card,
    );
  }
}

/// Hourglass and 'Wacht op bevestiging' (REQ-MOB-021).
class _WaitingLabel extends StatelessWidget {
  const _WaitingLabel();

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.onSurfaceVariant;
    return Row(
      children: [
        Icon(Icons.hourglass_top, size: 14, color: color),
        const SizedBox(width: 4),
        Text('Wacht op bevestiging', style: TextStyle(color: color)),
      ],
    );
  }
}
