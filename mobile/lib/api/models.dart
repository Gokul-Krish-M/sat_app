DateTime? _dt(dynamic v) => v == null ? null : DateTime.parse(v as String).toLocal();

class AppUser {
  final int id;
  final String empCode;
  final String name;
  final String? mobile;
  final String role;
  final bool hasPhone;
  final bool active;
  final bool enrolled;
  final bool hasPassword;
  final bool totpEnabled; // Google Authenticator linked (admins)

  AppUser.fromJson(Map<String, dynamic> j)
      : id = j['id'],
        empCode = j['emp_code'],
        name = j['name'],
        mobile = j['mobile'],
        role = j['role'],
        hasPhone = j['has_phone'],
        active = j['active'],
        enrolled = j['enrolled'] ?? false,
        hasPassword = j['has_password'] ?? false,
        totpEnabled = j['totp_enabled'] ?? false;

  bool get isAdmin => role == 'admin';
  String get photoPath => '/users/$id/photo';
}

class AppDevice {
  final int id;
  final bool isShared;
  final int? ownerUserId; // null: not registered to anyone
  final String ownerName;
  final String ownerEmpCode;
  final bool ownerIsAdmin;
  final DateTime registeredAt;

  AppDevice.fromJson(Map<String, dynamic> j)
      : id = j['id'],
        isShared = j['is_shared'],
        ownerUserId = j['owner_user_id'],
        ownerName = j['owner_name'] ?? '',
        ownerEmpCode = j['owner_emp_code'] ?? '',
        ownerIsAdmin = j['owner_is_admin'] ?? false,
        registeredAt = DateTime.parse(j['registered_at']).toLocal();
}

/// Server-chosen liveness action for one clock attempt (single use, short-lived).
class LivenessChallenge {
  final String id;
  final String action; // "blink" / "smile" / "none" (liveness turned off)
  final int framesRequired;

  /// Offices are set up: the phone must send its location from inside one.
  final bool locationRequired;

  LivenessChallenge.fromJson(Map<String, dynamic> j)
      : id = j['challenge_id'],
        action = j['action'],
        framesRequired = j['frames_required'],
        locationRequired = j['location_required'] ?? false;
}

class ClockResult {
  final bool accepted;
  final String? type; // IN / OUT
  final DateTime? ts;
  final String employeeName;
  final String message;

  ClockResult.fromJson(Map<String, dynamic> j)
      : accepted = j['accepted'],
        type = j['type'],
        ts = _dt(j['ts']),
        employeeName = j['employee_name'],
        message = j['message'];
}

class AttendanceEvent {
  final int id;
  final String type;
  final String status;
  final DateTime ts;
  final double? distance;
  final String liveness;
  final String deviceOwnerName;
  final String clockedByName;
  final String? selfieUrl;
  final String reason; // why a rejected attempt was rejected

  AttendanceEvent.fromJson(Map<String, dynamic> j)
      : id = j['id'],
        type = j['type'],
        status = j['status'],
        ts = DateTime.parse(j['ts']).toLocal(),
        distance = (j['distance'] as num?)?.toDouble(),
        liveness = j['liveness'] ?? '',
        deviceOwnerName = j['device_owner_name'] ?? '',
        clockedByName = j['clocked_by_name'] ?? '',
        selfieUrl = j['selfie_url'],
        reason = j['reason'] ?? '';

  bool get accepted => status == 'accepted';
}

double? _num(dynamic v) => (v as num?)?.toDouble();

/// One person's attendance for one day: times, hours and status.
class DayStats {
  final String status; // present / absent / still_in
  final DateTime? inTime; // first IN
  final DateTime? outTime; // last OUT
  final double? hours; // total worked
  final double? regularHours;
  final double? overtimeHours;

  DayStats(this.status, this.inTime, this.outTime, this.hours, this.regularHours,
      this.overtimeHours);

  DayStats.fromJson(Map<String, dynamic> j)
      : status = j['status'],
        inTime = _dt(j['in_time']),
        outTime = _dt(j['out_time']),
        hours = _num(j['hours']),
        regularHours = _num(j['regular_hours']),
        overtimeHours = _num(j['overtime_hours']);
}

class HistoryDay extends DayStats {
  final DateTime date;

  HistoryDay.fromJson(super.j)
      : date = DateTime.parse(j['date']),
        super.fromJson();
}

/// Day-by-day attendance of one employee over a date range, with totals.
class AttendanceHistory {
  final int userId;
  final String empCode;
  final String name;
  final DateTime from;
  final DateTime to;
  final double regularHoursPerDay;
  final int daysPresent;
  final int daysAbsent;
  final double totalHours;
  final double regularHours;
  final double overtimeHours;
  final List<HistoryDay> days; // newest first

  AttendanceHistory.fromJson(Map<String, dynamic> j)
      : userId = j['user_id'],
        empCode = j['emp_code'],
        name = j['name'],
        from = DateTime.parse(j['from_date']),
        to = DateTime.parse(j['to_date']),
        regularHoursPerDay = _num(j['regular_hours_per_day']) ?? 8,
        daysPresent = j['days_present'],
        daysAbsent = j['days_absent'],
        totalHours = _num(j['total_hours']) ?? 0,
        regularHours = _num(j['regular_hours']) ?? 0,
        overtimeHours = _num(j['overtime_hours']) ?? 0,
        days = (j['days'] as List).map((d) => HistoryDay.fromJson(d)).toList();
}

class DayRow {
  final int userId;
  final String empCode;
  final String name;
  final bool hasPhone;
  final DateTime? inTime;
  final DateTime? outTime;
  final double? hours;
  final double? regularHours;
  final double? overtimeHours;
  final String status; // present / absent / still_in
  final String inDeviceOwner;
  final String outDeviceOwner;
  final bool inViaOtherPhone;
  final bool outViaOtherPhone;
  final String? photoUrl;

  DayRow.fromJson(Map<String, dynamic> j)
      : userId = j['user_id'],
        empCode = j['emp_code'],
        name = j['name'],
        hasPhone = j['has_phone'],
        inTime = _dt(j['in_time']),
        outTime = _dt(j['out_time']),
        hours = _num(j['hours']),
        regularHours = _num(j['regular_hours']),
        overtimeHours = _num(j['overtime_hours']),
        status = j['status'],
        inDeviceOwner = j['in_device_owner'] ?? '',
        outDeviceOwner = j['out_device_owner'] ?? '',
        inViaOtherPhone = j['in_via_other_phone'] ?? false,
        outViaOtherPhone = j['out_via_other_phone'] ?? false,
        photoUrl = j['photo_url'];

  DayStats get stats =>
      DayStats(status, inTime, outTime, hours, regularHours, overtimeHours);
}

class DaySummary {
  final DateTime date;
  final int present;
  final int absent;
  final int stillIn;
  final double totalHours;
  final double overtimeHours;
  final List<DayRow> rows;

  DaySummary.fromJson(Map<String, dynamic> j)
      : date = DateTime.parse(j['date']),
        present = j['present'],
        absent = j['absent'],
        stillIn = j['still_in'],
        totalHours = _num(j['total_hours']) ?? 0,
        overtimeHours = _num(j['overtime_hours']) ?? 0,
        rows = (j['rows'] as List).map((r) => DayRow.fromJson(r)).toList();
}

/// A day of an import that can be fixed in the app: the file's cells and the problem.
class ImportIssue {
  final int day;
  final String inTime;
  final String outTime;
  final String diff;
  final String message;

  ImportIssue.fromJson(Map<String, dynamic> j)
      : day = j['day'],
        inTime = j['in_time'],
        outTime = j['out_time'],
        diff = j['diff'],
        message = j['message'];
}

/// One employee row of an attendance CSV import (preview or result).
class ImportRow {
  /// Position among the employee rows of the file (addresses fixes).
  final int index;
  final String name;

  /// matched / new / not_found / ambiguous / duplicate
  final String status;
  final String? empCode;
  final int days;
  final String hours;
  final int shifts;
  final String overtime;
  final List<String> warnings;
  final List<ImportIssue> issues;

  /// Days whose times were typed in the app.
  final List<int> fixed;

  ImportRow.fromJson(Map<String, dynamic> j)
      : index = j['index'],
        name = j['name'],
        status = j['status'],
        empCode = j['emp_code'],
        days = j['days'],
        hours = j['hours'],
        shifts = j['shifts'],
        overtime = j['overtime'],
        warnings = List<String>.from(j['warnings']),
        issues = (j['issues'] as List).map((i) => ImportIssue.fromJson(i)).toList(),
        fixed = List<int>.from(j['fixed']);

  bool get imported => status == 'matched' || status == 'new';
}

class ImportResult {
  final int year;
  final int month;
  final bool applied;
  final int days;
  final List<ImportRow> rows;
  final List<String> warnings;

  ImportResult.fromJson(Map<String, dynamic> j)
      : year = j['year'],
        month = j['month'],
        applied = j['applied'],
        days = j['days'],
        rows = (j['rows'] as List).map((r) => ImportRow.fromJson(r)).toList(),
        warnings = List<String>.from(j['warnings']);
}

/// Company clock-in rules (admin → Offices).
class ClockSettings {
  final bool livenessRequired;
  final int activeOffices; // 0: clock-in works anywhere

  ClockSettings.fromJson(Map<String, dynamic> j)
      : livenessRequired = j['liveness_required'],
        activeOffices = j['active_offices'];
}

/// A place staff may clock in from: within [radiusM] metres of (lat, lng).
class Office {
  final int? id;
  final String name;
  final double lat;
  final double lng;
  final int radiusM;
  final bool active;

  const Office({this.id, required this.name, required this.lat, required this.lng,
      required this.radiusM, this.active = true});

  Office.fromJson(Map<String, dynamic> j)
      : id = j['id'],
        name = j['name'],
        lat = (j['lat'] as num).toDouble(),
        lng = (j['lng'] as num).toDouble(),
        radiusM = j['radius_m'],
        active = j['active'];

  Map<String, Object> toJson() =>
      {'name': name, 'lat': lat, 'lng': lng, 'radius_m': radiusM, 'active': active};
}

/// Result of logging in (or of /auth/me when the app restarts).
class LoginInfo {
  final String token; // empty from /auth/me
  final AppUser user;
  final AppDevice device;

  /// This phone is registered to the user: clock-in/out works here.
  final bool canClock;

  /// Why clock-in doesn't work on this phone (empty when it does).
  final String clockNote;

  LoginInfo.fromJson(Map<String, dynamic> j)
      : token = j['token'] ?? '',
        user = AppUser.fromJson(j['user']),
        device = AppDevice.fromJson(j['device']),
        canClock = j['can_clock'] ?? true,
        clockNote = j['clock_note'] ?? '';
}

/// Clocked in right now? (Employees may clock out and back in any number of times.)
class ClockStatus {
  final bool clockedIn;
  final DateTime? since; // the open IN, or the last OUT

  ClockStatus(this.clockedIn, this.since);

  ClockStatus.fromJson(Map<String, dynamic> j)
      : clockedIn = j['clocked_in'] as bool,
        since = _dt(j['since']);
}
