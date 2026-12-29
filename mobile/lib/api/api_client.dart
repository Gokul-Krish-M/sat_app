import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:intl/intl.dart';

import '../config.dart';
import '../salary/salary_models.dart';
import 'models.dart';

class ApiException implements Exception {
  final int status;
  final String message;

  /// Google Authenticator state from the server's X-2FA header, if the request
  /// needs a code: "setup_required" / "code_required" / "invalid" / "locked".
  final String? twoFactor;
  ApiException(this.status, this.message, {this.twoFactor});
  @override
  String toString() => message;
}

final _ymd = DateFormat('yyyy-MM-dd');

class ApiClient {
  ApiClient({this.onUnauthorized});

  String? token;

  /// Called on 401 (token expired, or admin reset this phone).
  void Function()? onUnauthorized;

  Map<String, String> get authHeaders =>
      token == null ? {} : {'Authorization': 'Bearer $token'};

  Uri _uri(String path, [Map<String, String>? query]) =>
      Uri.parse('$apiUrl$path').replace(queryParameters: query);

  String imageUrl(String path) => '$apiUrl$path';

  Future<dynamic> _send(Future<http.Response> req) async {
    final http.Response res;
    try {
      res = await req.timeout(const Duration(seconds: 30));
    } catch (_) {
      throw ApiException(0, 'Cannot reach server. Check internet.');
    }
    return _decode(res);
  }

  dynamic _decode(http.Response res) {
    if (res.statusCode == 401 && token != null) onUnauthorized?.call();
    if (res.statusCode >= 400) {
      String msg = 'Error ${res.statusCode}';
      try {
        final detail = jsonDecode(utf8.decode(res.bodyBytes))['detail'];
        msg = detail is String ? detail : msg;
      } catch (_) {}
      throw ApiException(res.statusCode, msg, twoFactor: res.headers['x-2fa']);
    }
    if (res.statusCode == 204 || res.bodyBytes.isEmpty) return null;
    return jsonDecode(utf8.decode(res.bodyBytes));
  }

  Future<dynamic> _get(String path, [Map<String, String>? q]) =>
      _send(http.get(_uri(path, q), headers: authHeaders));

  /// Header carrying a Google Authenticator code (salary / admin changes).
  static Map<String, String> _totp(String? code) => code == null ? {} : {'X-TOTP-Code': code};

  Future<dynamic> _json(String method, String path, Object body, {String? totp}) {
    final req = http.Request(method, _uri(path))
      ..headers.addAll({...authHeaders, ..._totp(totp), 'Content-Type': 'application/json'})
      ..body = jsonEncode(body);
    return _send(req.send().then(http.Response.fromStream));
  }

  Future<dynamic> _delete(String path, {String? totp}) =>
      _send(http.delete(_uri(path), headers: {...authHeaders, ..._totp(totp)}));

  Future<dynamic> _multipart(
      String path, Map<String, String> fields, Map<String, List<Uint8List>> files) {
    final req = http.MultipartRequest('POST', _uri(path))
      ..headers.addAll(authHeaders)
      ..fields.addAll(fields);
    files.forEach((name, list) {
      for (var i = 0; i < list.length; i++) {
        req.files.add(http.MultipartFile.fromBytes(name, list[i], filename: '$name$i.jpg'));
      }
    });
    return _send(req.send().then(http.Response.fromStream));
  }

  // ---------- auth ----------

  /// Admins also send [totpCode] (Google Authenticator, every login). Without it the
  /// server answers with ApiException.twoFactor "code_required" or "setup_required".
  Future<LoginInfo> login(String mobile, String password, String deviceId, String deviceModel,
          {String? totpCode}) async =>
      LoginInfo.fromJson(await _json('POST', '/auth/login', {
        'mobile': mobile,
        'password': password,
        'device_id': deviceId,
        'device_model': deviceModel,
        'totp_code': ?totpCode,
      }));

  /// First admin login without Google Authenticator: the key to link.
  /// Returns (secret, otpauth URI for the QR code).
  Future<(String, String)> loginTotpSetup(
      String mobile, String password, String deviceId, String deviceModel) async {
    final j = await _json('POST', '/auth/login/2fa-setup', {
      'mobile': mobile,
      'password': password,
      'device_id': deviceId,
      'device_model': deviceModel,
    });
    return (j['secret'] as String, j['otpauth_uri'] as String);
  }

  /// Start linking Google Authenticator. Returns (secret, otpauth URI for the QR code).
  /// [code] is needed only when replacing an already linked authenticator.
  Future<(String, String)> totpSetup(String password, {String? code}) async {
    final j = await _json('POST', '/auth/2fa/setup', {'password': password, 'code': ?code});
    return (j['secret'] as String, j['otpauth_uri'] as String);
  }

  Future<AppUser> totpConfirm(String code) async =>
      AppUser.fromJson(await _json('POST', '/auth/2fa/confirm', {'code': code}));

  Future<LoginInfo> me() async => LoginInfo.fromJson(await _get('/auth/me'));

  // ---------- attendance ----------

  /// Step 1 of clocking in: the server picks the blink/smile action ("none" when off).
  Future<LivenessChallenge> challenge({int? forUserId}) async =>
      LivenessChallenge.fromJson(await _json('POST', '/attendance/challenge', {
        'for_user_id': ?forUserId,
      }));

  /// Step 2: final photo plus the live frames that show the action.
  Future<ClockResult> clock({
    required String challengeId,
    required Uint8List image,
    required List<Uint8List> frames,
    int? forUserId,
    double? lat,
    double? lng,
    double? accuracyM,
  }) async {
    final fields = <String, String>{'challenge_id': challengeId};
    if (forUserId != null) fields['for_user_id'] = '$forUserId';
    if (lat != null && lng != null) {
      fields['lat'] = '$lat';
      fields['lng'] = '$lng';
      if (accuracyM != null) fields['accuracy_m'] = '$accuracyM';
    }
    return ClockResult.fromJson(await _multipart('/attendance/clock', fields, {
      'image': [image],
      'frames': frames,
    }));
  }

  /// My own attendance history (the server only ever returns the caller's data).
  Future<AttendanceHistory> myHistory(DateTime from, DateTime to) async =>
      AttendanceHistory.fromJson(await _get(
          '/attendance/me/history', {'from': _ymd.format(from), 'to': _ymd.format(to)}));

  /// My own IN/OUT events on one day.
  Future<List<AttendanceEvent>> myDay(DateTime day) async =>
      (await _get('/attendance/me/day', {'day': _ymd.format(day)}) as List)
          .map((e) => AttendanceEvent.fromJson(e))
          .toList();

  /// Clocked in right now (also for a night shift that started yesterday)?
  Future<ClockStatus> myStatus() async => ClockStatus.fromJson(await _get('/attendance/me/status'));

  Future<List<AttendanceEvent>> myToday() async =>
      (await _get('/attendance/me/today') as List).map((e) => AttendanceEvent.fromJson(e)).toList();

  Future<List<AppUser>> sharedStaff() async =>
      (await _get('/attendance/shared/staff') as List).map((e) => AppUser.fromJson(e)).toList();

  // ---------- admin ----------

  Future<List<AppUser>> employees() async =>
      (await _get('/admin/employees') as List).map((e) => AppUser.fromJson(e)).toList();

  /// The server assigns the employee number (EMP001, EMP002, ...).
  Future<AppUser> createEmployee(
      {required String name,
      required bool hasPhone,
      String? mobile,
      String? password,
      String role = 'employee',
      String? totp}) async {
    return AppUser.fromJson(await _json('POST', '/admin/employees', {
      'name': name,
      'mobile': ?mobile,
      'has_phone': hasPhone,
      'password': ?password,
      'role': role,
    }, totp: totp));
  }

  Future<AppUser> updateEmployee(int id,
      {String? name,
      String? mobile,
      bool? hasPhone,
      String? password,
      bool? active,
      String? totp}) async {
    return AppUser.fromJson(await _json('PATCH', '/admin/employees/$id', {
      'name': ?name,
      'mobile': ?mobile,
      'has_phone': ?hasPhone,
      'password': ?password,
      'active': ?active,
    }, totp: totp));
  }

  Future<void> removeEmployee(int id, {String? totp}) =>
      _delete('/admin/employees/$id', totp: totp);

  /// Brings back a removed employee (same employee number, history and salary rates).
  /// [mobile] / [password] replace the old ones only when given.
  Future<AppUser> restoreEmployee(int id,
      {String? mobile, String? password, String? totp}) async {
    return AppUser.fromJson(await _json('POST', '/admin/employees/$id/restore', {
      'mobile': ?mobile,
      'password': ?password,
    }, totp: totp));
  }

  Future<AppUser> enroll(int id, List<Uint8List> photos) async =>
      AppUser.fromJson(await _multipart('/admin/employees/$id/enroll', {}, {'photos': photos}));

  Future<List<AppDevice>> devices() async =>
      (await _get('/admin/devices') as List).map((e) => AppDevice.fromJson(e)).toList();

  Future<AppDevice> setDeviceShared(int id, bool shared) async =>
      AppDevice.fromJson(await _json('PATCH', '/admin/devices/$id', {'is_shared': shared}));

  Future<void> resetDevice(int id) =>
      _send(http.delete(_uri('/admin/devices/$id'), headers: authHeaders));

  Future<DaySummary> daySummary(DateTime day) async =>
      DaySummary.fromJson(await _get('/admin/attendance', {'day': _ymd.format(day)}));

  Future<List<AttendanceEvent>> userEvents(int userId, DateTime day) async =>
      (await _get('/admin/attendance/$userId/events', {'day': _ymd.format(day)}) as List)
          .map((e) => AttendanceEvent.fromJson(e))
          .toList();

  /// Admin: one employee's day-by-day history.
  Future<AttendanceHistory> userHistory(int userId, DateTime from, DateTime to) async =>
      AttendanceHistory.fromJson(await _get('/admin/attendance/$userId/history',
          {'from': _ymd.format(from), 'to': _ymd.format(to)}));

  // ---------- salary (admin) ----------

  Future<List<SalaryEmployee>> salaryEmployees() async =>
      (await _get('/admin/salary/employees') as List)
          .map((e) => SalaryEmployee.fromJson(e))
          .toList();

  Future<SalaryConfig> setSalaryConfig(int userId, Map<String, Object> body,
          {String? totp}) async =>
      SalaryConfig.fromJson(
          await _json('PUT', '/admin/salary/employees/$userId/config', body, totp: totp));

  Future<SalarySlip> salarySlip(int userId, int year, int month) async =>
      SalarySlip.fromJson(await _get('/admin/salary/$userId/$year/$month'));

  /// Server-side validation + calculation of the edits, without saving.
  Future<SalarySlip> calculateSalary(int userId, int year, int month, Map overrides) async =>
      SalarySlip.fromJson(await _json(
          'POST', '/admin/salary/$userId/$year/$month/calculate', {'overrides': overrides}));

  Future<SalarySlip> saveSalaryDraft(int userId, int year, int month, Map overrides,
          {String? totp}) async =>
      SalarySlip.fromJson(await _json(
          'PUT', '/admin/salary/$userId/$year/$month', {'overrides': overrides}, totp: totp));

  Future<SalarySlip> finalizeSalary(int userId, int year, int month, Map overrides,
          {String? totp}) async =>
      SalarySlip.fromJson(await _json(
          'POST', '/admin/salary/$userId/$year/$month/finalize', {'overrides': overrides},
          totp: totp));

  /// A finalized salary slip as a PDF: (file name, bytes). Drafts give a 409.
  Future<(String, Uint8List)> salarySlipPdf(int userId, int year, int month) async {
    final res = await http
        .get(_uri('/admin/salary/$userId/$year/$month/pdf'), headers: authHeaders)
        .timeout(const Duration(seconds: 60));
    _decode(res.statusCode >= 400 ? res : http.Response('', 204));
    final name = RegExp(r'filename="([^"]+)"')
            .firstMatch(res.headers['content-disposition'] ?? '')
            ?.group(1) ??
        'salary_slip_${userId}_${year}_$month.pdf';
    return (name, res.bodyBytes);
  }

  Future<List<Holiday>> holidays(int year) async =>
      (await _get('/admin/salary/holidays', {'year': '$year'}) as List)
          .map((h) => Holiday.fromJson(h))
          .toList();

  Future<void> addHoliday(DateTime day, String name, {String? totp}) =>
      _json('POST', '/admin/salary/holidays', {'day': _ymd.format(day), 'name': name},
          totp: totp);

  Future<void> deleteHoliday(int id, {String? totp}) =>
      _delete('/admin/salary/holidays/$id', totp: totp);

  // ---------- clock-in rules & offices ----------

  Future<ClockSettings> clockSettings() async =>
      ClockSettings.fromJson(await _get('/admin/clock-settings'));

  Future<ClockSettings> setLivenessRequired(bool on) async => ClockSettings.fromJson(
      await _json('PUT', '/admin/clock-settings', {'liveness_required': on}));

  Future<List<Office>> offices() async =>
      (await _get('/admin/offices') as List).map((o) => Office.fromJson(o)).toList();

  Future<Office> saveOffice(Office o) async => Office.fromJson(o.id == null
      ? await _json('POST', '/admin/offices', o.toJson())
      : await _json('PUT', '/admin/offices/${o.id}', o.toJson()));

  Future<void> deleteOffice(int id) => _delete('/admin/offices/$id');

  /// Returns (filename, bytes) of one month's attendance sheet (register layout).
  Future<(String, Uint8List)> attendanceCsv(int year, int month) async {
    final res = await http
        .get(_uri('/admin/reports/attendance.csv', {'year': '$year', 'month': '$month'}),
            headers: authHeaders)
        .timeout(const Duration(seconds: 60));
    _decode(res.statusCode >= 400 ? res : http.Response('', 204));
    final name = RegExp(r'filename="([^"]+)"')
            .firstMatch(res.headers['content-disposition'] ?? '')
            ?.group(1) ??
        'attendance.csv';
    return (name, res.bodyBytes);
  }

  /// Preview (apply: false) or import a month of attendance from a CSV sheet.
  /// fixes: [{row, day, in, out}] times typed in the app, replacing those days' cells.
  Future<ImportResult> importAttendance(int year, int month, Uint8List csv, String filename,
      {bool apply = false,
      bool createMissing = false,
      List<Map<String, Object>> fixes = const [],
      String? totp}) async {
    final req = http.MultipartRequest('POST', _uri('/admin/reports/attendance-import'))
      ..headers.addAll({...authHeaders, ..._totp(totp)})
      ..fields.addAll({
        'year': '$year',
        'month': '$month',
        'apply': '$apply',
        'create_missing': '$createMissing',
        'fixes': jsonEncode(fixes),
      })
      ..files.add(http.MultipartFile.fromBytes('file', csv, filename: filename));
    return ImportResult.fromJson(await _send(req.send().then(http.Response.fromStream)));
  }
}
