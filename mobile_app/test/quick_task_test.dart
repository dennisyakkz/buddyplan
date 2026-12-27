// REQ-MOB-091: who a quick task is for when the sheet opens.
import 'package:buddyplan_mobile/shopping/shopping.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('quick task defaults', () {
    // a caregiver with exactly one supported person: that person
    expect(quickTaskPerson(manageableSupported: [7], me: 1, meManageable: true),
        7);
    // several supported people: the caregiver chooses
    expect(
        quickTaskPerson(manageableSupported: [7, 8], me: 1, meManageable: true),
        isNull);
    // no supported people: themself, if they manage their own tasks
    expect(
        quickTaskPerson(manageableSupported: [], me: 1, meManageable: true), 1);
    expect(quickTaskPerson(manageableSupported: [], me: 1, meManageable: false),
        isNull);
  });
}
