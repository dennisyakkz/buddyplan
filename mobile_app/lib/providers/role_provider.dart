import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/preferences.dart';
import 'persons_provider.dart';

/// The roles of REQ-BE-025, as the API gives them (REQ-BE-027).
const roleCaregiver = 'caregiver';
const roleSupported = 'supported';
const roleOther = 'other';

/// What the app offers for a role (REQ-MOB-090).
class RoleFeatures {
  /// Opens on 'Nu' and today's own tasks, in large type; no editing.
  final bool supportedMode;

  /// The '+' button with 'Snelle taak' and 'Boodschappen'.
  final bool canPlan;

  /// 'Boodschappenlijsten' in the menu.
  final bool canManageLists;

  const RoleFeatures({
    required this.supportedMode,
    required this.canPlan,
    required this.canManageLists,
  });

  factory RoleFeatures.of(String role) => role == roleSupported
      ? const RoleFeatures(
          supportedMode: true, canPlan: false, canManageLists: false)
      : const RoleFeatures(
          supportedMode: false, canPlan: true, canManageLists: true);
}

/// The logged-in person's role: from the persons list once loaded (it is read
/// again at each refresh), until then the last known one.
final myRoleProvider = Provider<String>((ref) {
  final persons = ref.watch(personsProvider).persons;
  for (final p in persons) {
    if (p.isMe) return p.role;
  }
  return AppPreferences.myRole;
});

final myIdProvider = Provider<int?>((ref) {
  final persons = ref.watch(personsProvider).persons;
  for (final p in persons) {
    if (p.isMe) return p.id;
  }
  return AppPreferences.myId;
});

final roleFeaturesProvider =
    Provider<RoleFeatures>((ref) => RoleFeatures.of(ref.watch(myRoleProvider)));
