import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:uuid/uuid.dart';

import '../api/api_client.dart';
import '../api/models.dart';

/// Holds login state. The device id is a random UUID created on first launch;
/// the server binds it to the employee who logs in on this phone.
class Session extends ChangeNotifier {
  Session() {
    api.onUnauthorized = () => logout(message: 'Session ended. Please log in again.');
  }

  final api = ApiClient();
  final _storage = const FlutterSecureStorage();

  AppUser? user;
  AppDevice? device;

  /// Clock-in/out works on this phone (it is registered to the user).
  bool canClock = true;
  String clockNote = '';
  bool restoring = true;
  String? logoutMessage;

  bool get loggedIn => user != null;

  Future<String> _deviceId(String mobile) async {
    var id = await _storage.read(key: 'device_id');
    if (id == null) {
      id = const Uuid().v4();
      await _storage.write(key: 'device_id', value: id);
    }
    // Debug builds only: each mobile number gets its own device id, so one test
    // phone can log in as the admin and as an employee. Release builds bind the
    // phone to a single person as intended.
    if (kDebugMode) {
      final digits = mobile.replaceAll(RegExp(r'\D'), '');
      final last10 = digits.length > 10 ? digits.substring(digits.length - 10) : digits;
      id = '$id-dev-$last10';
    }
    return id;
  }

  Future<void> restore() async {
    try {
      final token = await _storage.read(key: 'token');
      if (token != null) {
        api.token = token;
        _apply(await api.me());
      }
    } on ApiException catch (e) {
      if (e.status == 401) await _storage.delete(key: 'token');
      // Offline: stay on login screen; user can retry.
      api.token = null;
    } finally {
      restoring = false;
      notifyListeners();
    }
  }

  void _apply(LoginInfo i) {
    user = i.user;
    device = i.device;
    canClock = i.canClock;
    clockNote = i.clockNote;
  }

  static String get _model {
    final m = '${Platform.operatingSystem} ${Platform.operatingSystemVersion}';
    return m.length > 120 ? m.substring(0, 120) : m;
  }

  /// Admins pass [totpCode]; see ApiClient.login.
  Future<void> login(String mobile, String password, {String? totpCode}) async {
    final i = await api.login(mobile.trim(), password, await _deviceId(mobile), _model,
        totpCode: totpCode);
    api.token = i.token;
    await _storage.write(key: 'token', value: i.token);
    _apply(i);
    logoutMessage = null;
    notifyListeners();
  }

  /// First admin login: the Google Authenticator key to link. (secret, otpauth URI)
  Future<(String, String)> loginTotpSetup(String mobile, String password) async =>
      api.loginTotpSetup(mobile.trim(), password, await _deviceId(mobile), _model);

  /// Re-fetch user/device (e.g. admin just marked this phone as shared).
  Future<void> refresh() async {
    _apply(await api.me());
    notifyListeners();
  }

  Future<void> logout({String? message}) async {
    await _storage.delete(key: 'token');
    api.token = null;
    user = null;
    device = null;
    canClock = true;
    clockNote = '';
    logoutMessage = message;
    notifyListeners();
  }
}
