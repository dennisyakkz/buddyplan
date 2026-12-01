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
  });

  /// Done, or waiting for approval: either way it cannot be completed again.
  bool get isReported => completed || waitingForApproval;

  TaskItem copyWith({bool? completed, bool? waitingForApproval}) => TaskItem(
        id: id,
        title: title,
        description: description,
        icon: icon,
        personId: personId,
        date: date,
        completed: completed ?? this.completed,
        waitingForApproval: waitingForApproval ?? this.waitingForApproval,
        needsApproval: needsApproval,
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
      };
}
