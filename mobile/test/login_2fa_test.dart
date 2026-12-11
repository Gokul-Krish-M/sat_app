import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/auth/login_screen.dart';
import 'package:attendance_app/auth/session.dart';
import 'package:attendance_app/auth/two_factor.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// Login answers like the server: an admin needs a code (or linking, the first time).
class FakeSession extends Session {
  FakeSession({this.admin = false, this.linked = true});
  final bool admin;
  bool linked;
  final calls = <String?>[]; // totp codes sent with each login

  @override
  Future<void> login(String mobile, String password, {String? totpCode}) async {
    calls.add(totpCode);
    if (!admin) return;
    if (!linked && totpCode == null) {
      throw ApiException(403, 'Link it', twoFactor: 'setup_required');
    }
    if (totpCode == null) {
      throw ApiException(403, 'Enter the code', twoFactor: 'code_required');
    }
    if (totpCode != '123456') {
      throw ApiException(403, 'Wrong or already used code', twoFactor: 'invalid');
    }
    linked = true;
  }

  @override
  Future<(String, String)> loginTotpSetup(String mobile, String password) async =>
      ('JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP', 'otpauth://totp/SAT%20Clock-in:x?secret=JBSW');
}

/// The login button spins while the dialog is open, so pumpAndSettle never settles.
Future<void> settle(WidgetTester t) async {
  for (var i = 0; i < 10; i++) {
    await t.pump(const Duration(milliseconds: 100));
  }
}

Future<void> pumpLogin(WidgetTester t, Session s) async {
  t.view.physicalSize = const Size(411, 891);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  await t.pumpWidget(MaterialApp(home: LoginScreen(session: s)));
  await t.enterText(find.widgetWithText(TextField, 'Mobile number'), '9876543210');
  await t.enterText(find.widgetWithText(TextField, 'Password'), 'Admin@1234');
  await t.tap(find.byIcon(Icons.arrow_forward));
  await settle(t);
}

Future<void> enterCode(WidgetTester t, String code, String button) async {
  await t.enterText(find.byType(TextField).last, code);
  await t.pump();
  await t.tap(find.widgetWithText(FilledButton, button));
  await settle(t);
}

void main() {
  testWidgets('employees log in without a code', (t) async {
    final s = FakeSession();
    await pumpLogin(t, s);
    expect(s.calls, [null]);
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('admin: asks for the code, again after a wrong one', (t) async {
    final s = FakeSession(admin: true);
    await pumpLogin(t, s);
    expect(find.text('Admin login'), findsOneWidget);
    await enterCode(t, '000000', 'Confirm');
    expect(find.text('Wrong or already used code'), findsOneWidget);
    await enterCode(t, '123456', 'Confirm');
    expect(s.calls, [null, '000000', '123456']);
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('admin: cancelling the code dialog stays on the login screen', (t) async {
    final s = FakeSession(admin: true);
    await pumpLogin(t, s);
    await t.tap(find.text('Cancel'));
    await settle(t);
    expect(s.calls, [null]);
    expect(find.byIcon(Icons.arrow_forward), findsOneWidget);
  });

  testWidgets('admin first login: link Google Authenticator, its code logs in', (t) async {
    final s = FakeSession(admin: true, linked: false);
    await pumpLogin(t, s);
    expect(find.byType(TwoFactorSetupScreen), findsOneWidget);
    expect(find.textContaining('every login asks for its 6-digit code'), findsOneWidget);
    expect(find.text('JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP'), findsOneWidget);
    await t.scrollUntilVisible(find.widgetWithText(FilledButton, 'Link'), 200,
        scrollable: find
            .descendant(of: find.byType(TwoFactorSetupScreen), matching: find.byType(Scrollable))
            .first);
    await enterCode(t, '999999', 'Link');
    expect(find.text('Wrong or already used code'), findsOneWidget); // stays to retry
    await enterCode(t, '123456', 'Link');
    expect(s.calls, [null, '999999', '123456']);
    expect(find.byType(TwoFactorSetupScreen), findsNothing);
    expect(s.linked, isTrue);
  });
}
