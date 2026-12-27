class TaskItem {
  final String id;
  final String title;
  final String description;
  final String icon;
  final int? personId;
  final DateTime date;
  bool completed;

  /// Reported as done, waiting for a parent's approval (REQ-MOB-021, REQ-BE-035).
  final bool waitingForApproval;

  /// Completing it here makes it wait for approval; kept for offline use.
  final bool needsApproval;

  /// The shopping list of a shopping task and how many items are still open
  /// on this date (REQ-BE-192); who created the task may tick items off.
  final int? shoppingListId;
  final int? shoppingOpen;
  final int? createdById;

  TaskItem({
    required this.id,
    required this.title,
    required this.description,
    required this.icon,
    required this.personId,
    required this.date,
    required this.completed,
    this.waitingForApproval = false,
    this.needsApproval = false,
    this.shoppingListId,
    this.shoppingOpen,
    this.createdById,
  });

  bool get isShopping => shoppingListId != null;

  /// Done, or waiting for approval: either way it cannot be completed again.
  bool get isReported => completed || waitingForApproval;

  TaskItem copyWith(
          {bool? completed, bool? waitingForApproval, int? shoppingOpen}) =>
      TaskItem(
        id: id,
        title: title,
        description: description,
        icon: icon,
        personId: personId,
        date: date,
        completed: completed ?? this.completed,
        waitingForApproval: waitingForApproval ?? this.waitingForApproval,
        needsApproval: needsApproval,
        shoppingListId: shoppingListId,
        shoppingOpen: shoppingOpen ?? this.shoppingOpen,
        createdById: createdById,
      );

  factory TaskItem.fromJson(Map<String, dynamic> json) {
    return TaskItem(
      id: json['id'] as String,
      title: json['title'] as String,
      description: (json['description'] as String?) ?? '',
      icon: (json['icon'] as String?) ?? 'md:check_circle',
      personId: json['person_id'] as int?,
      date: DateTime.parse(json['date'] as String),
      completed: (json['completed'] as bool?) ?? false,
      waitingForApproval: (json['waiting_for_approval'] as bool?) ?? false,
      needsApproval: (json['needs_approval'] as bool?) ?? false,
      shoppingListId: json['shopping_list_id'] as int?,
      shoppingOpen: json['shopping_open'] as int?,
      createdById: json['created_by_id'] as int?,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'title': title,
        'description': description,
        'icon': icon,
        'person_id': personId,
        'date': date.toIso8601String().split('T').first,
        'completed': completed,
        'waiting_for_approval': waitingForApproval,
        'needs_approval': needsApproval,
        'shopping_list_id': shoppingListId,
        'shopping_open': shoppingOpen,
        'created_by_id': createdById,
      };
}
