import '../core/api/models.dart';

/// The roles the server knows, highest first, with the weight the server gives
/// each (mirrored from the server's permission matrix). The phone uses this
/// only to choose which home to show and what to hide; **the server decides
/// what anyone may actually do** and refuses the rest.
const roleRank = <String, int>{
  'admin_l1': 100,
  'admin_l2': 90,
  'admin_l3': 80,
  'manager_l1': 70,
  'manager_l2': 60,
  'manager_l3': 50,
  'supervisor': 40,
  'staff': 10,
};

/// Which home screen a person gets.
enum HomeKind { staff, supervisor, manager, admin, none }

/// The home for the highest role in [roles]. Someone who holds no role at all
/// can do nothing yet: [HomeKind.none].
HomeKind homeFor(Iterable<RoleHeld> roles) {
  String? best;
  for (final r in roles) {
    if (!roleRank.containsKey(r.role)) continue;
    if (best == null || roleRank[r.role]! > roleRank[best]!) best = r.role;
  }
  if (best == null) return HomeKind.none;
  if (best.startsWith('admin')) return HomeKind.admin;
  if (best.startsWith('manager')) return HomeKind.manager;
  if (best == 'supervisor') return HomeKind.supervisor;
  return HomeKind.staff;
}

/// A plain name for a role, for the person to read.
String roleLabel(String role) => switch (role) {
  'admin_l1' => 'Admin (company)',
  'admin_l2' => 'Admin (region)',
  'admin_l3' => 'Admin (site)',
  'manager_l1' => 'Manager (region)',
  'manager_l2' => 'Manager (site)',
  'manager_l3' => 'Manager (team)',
  'supervisor' => 'Supervisor',
  'staff' => 'Staff',
  _ => role,
};

/// The highest role in [roles], for showing under a name; null for none.
String? topRole(Iterable<RoleHeld> roles) {
  String? best;
  for (final r in roles) {
    if (!roleRank.containsKey(r.role)) continue;
    if (best == null || roleRank[r.role]! > roleRank[best]!) best = r.role;
  }
  return best;
}

/// The permission codes the server says this person holds.
class Permissions {
  const Permissions(this.codes);

  factory Permissions.of(Me? me) => Permissions({...?me?.permissions});

  final Set<String> codes;

  bool has(String code) => codes.contains(code);
}
