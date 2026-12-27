// REQ-MOB-090: what the app offers per role.
import 'package:buddyplan_mobile/models/person.dart';
import 'package:buddyplan_mobile/providers/role_provider.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('role features per role', () {
    final caregiver = RoleFeatures.of(roleCaregiver);
    expect(caregiver.supportedMode, isFalse);
    expect(caregiver.canPlan, isTrue);
    expect(caregiver.canManageLists, isTrue);

    final supported = RoleFeatures.of(roleSupported);
    expect(supported.supportedMode, isTrue);
    expect(supported.canPlan, isFalse);
    expect(supported.canManageLists, isFalse);

    final other = RoleFeatures.of(roleOther);
    expect(other.supportedMode, isFalse);
    expect(other.canPlan, isTrue);
    expect(other.canManageLists, isTrue);

    // an unknown role behaves as 'other'
    expect(RoleFeatures.of('baas').supportedMode, isFalse);
  });

  test('role read from the person list', () {
    final p = Person.fromJson({'id': 1, 'name': 'Kind', 'role': 'supported'});
    expect(p.role, roleSupported);
    expect(Person.fromJson({'id': 2, 'name': 'Oud'}).role, roleOther);
  });
}
