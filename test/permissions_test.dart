import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/models.dart';
import 'package:trust_punch/src/connected/core/version.dart';
import 'package:trust_punch/src/connected/rbac/permissions.dart';

RoleHeld _r(String role) => RoleHeld(role, 'tenant', 't');

void main() {
  group('which home', () {
    test('the highest role decides', () {
      expect(homeFor([_r('staff')]), HomeKind.staff);
      expect(homeFor([_r('supervisor')]), HomeKind.supervisor);
      expect(homeFor([_r('manager_l3')]), HomeKind.manager);
      expect(homeFor([_r('manager_l1')]), HomeKind.manager);
      expect(homeFor([_r('admin_l3')]), HomeKind.admin);
      expect(homeFor([_r('admin_l1')]), HomeKind.admin);
      expect(
        homeFor([_r('staff'), _r('manager_l2'), _r('supervisor')]),
        HomeKind.manager,
      );
      expect(homeFor([_r('staff'), _r('admin_l2')]), HomeKind.admin);
    });

    test('no role, or one this app does not know, is "none"', () {
      expect(homeFor(const []), HomeKind.none);
      expect(homeFor([_r('wizard')]), HomeKind.none);
      expect(homeFor([_r('wizard'), _r('staff')]), HomeKind.staff);
    });

    test('every role has a plain name and ranks as the server does', () {
      for (final role in roleRank.keys) {
        expect(roleLabel(role), isNot(role), reason: role);
      }
      expect(topRole([_r('staff'), _r('admin_l1')]), 'admin_l1');
      expect(topRole(const []), isNull);
      expect(roleRank['admin_l1'], 100);
      expect(roleRank['staff'], 10);
    });
  });

  test('permissions come from what the server said', () {
    const me = Me(
      id: 'u',
      username: 'u',
      displayName: 'U',
      roles: [],
      permissions: ['sites.read', 'shifts.read'],
      mfaSetupRequired: false,
      passwordChangeRequired: false,
    );
    final p = Permissions.of(me);
    expect(p.has('sites.read'), isTrue);
    expect(p.has('payroll.run'), isFalse);
    expect(Permissions.of(null).has('sites.read'), isFalse);
  });

  group('the version check', () {
    test('older, same and newer', () {
      expect(isOlder('1.0.0', '1.0.1'), isTrue);
      expect(isOlder('1.0.0', '1.1.0'), isTrue);
      expect(isOlder('1.9.9', '2.0.0'), isTrue);
      expect(isOlder('1.0.0', '1.0.0'), isFalse);
      expect(isOlder('1.2.0', '1.1.9'), isFalse);
      expect(isOlder('2.0.0', '1.99.99'), isFalse);
      expect(isOlder('1.0.10', '1.0.9'), isFalse, reason: 'numbers, not text');
    });

    test('a build number, a short version or a tag does not confuse it', () {
      expect(isOlder('1.0.0+7', '1.0.1'), isTrue);
      expect(isOlder('1.0.0+7', '1.0.0'), isFalse);
      expect(isOlder('1.0', '1.0.1'), isTrue);
      expect(isOlder('2', '1.5.0'), isFalse);
      expect(isOlder('1.0.0-beta', '1.0.0'), isFalse);
    });

    test('something that is not a version never locks anyone out', () {
      expect(isOlder('1.0.0', 'soon'), isFalse);
      expect(isOlder('dev', '9.9.9'), isFalse);
      expect(isOlder('1.0.0', ''), isFalse);
      expect(isOlder('1.0.0', '1.0.0.0'), isFalse);
    });

    test('the app\'s version constant is the one in pubspec.yaml', () {
      final line = File(
        'pubspec.yaml',
      ).readAsLinesSync().firstWhere((l) => l.startsWith('version:'));
      final declared = line.split(':').last.trim().split('+').first;
      expect(
        appVersion,
        declared,
        reason: 'update lib/src/connected/core/version.dart with pubspec',
      );
    });
  });
}
