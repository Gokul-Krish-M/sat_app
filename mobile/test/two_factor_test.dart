import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/auth/two_factor.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// Pumps a button that runs [withTwoFactor] with [action]; the result lands in [out].
Future<void> pumpRunner(WidgetTester t, Future<String> Function(String?) action,
    List<String?> out) async {
  await t.pumpWidget(MaterialApp(
    home: Builder(
      builder: (context) => TextButton(
        onPressed: () async => out.add(await withTwoFactor(context, ApiClient(), action)),
        child: const Text('run'),
      ),
    ),
  ));
  await t.tap(find.text('run'));
  await t.pumpAndSettle();
}

ApiException needs(String state) => ApiException(403, 'msg $state', twoFactor: state);

void main() {
  testWidgets('no code needed: runs once, no dialog', (t) async {
    final codes = <String?>[];
    final out = <String?>[];
    await pumpRunner(t, (c) async {
      codes.add(c);
      return 'ok';
    }, out);
    expect(codes, [null]);
    expect(out, ['ok']);
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('asks for the code and retries with it; wrong code asks again', (t) async {
    final codes = <String?>[];
    final out = <String?>[];
    await pumpRunner(t, (c) async {
      codes.add(c);
      if (c == null) throw needs('code_required');
      if (c == '111111') throw needs('invalid');
      return 'saved';
    }, out);

    expect(find.text('Enter the 6-digit code from Google Authenticator.'), findsOneWidget);
    await t.enterText(find.byType(TextField), '111111');
    await t.pump(); // rebuild: the Confirm button enables at 6 digits
    await t.tap(find.widgetWithText(FilledButton, 'Confirm'));
    await t.pumpAndSettle();
    // Server said invalid: dialog comes back with the error
    expect(find.text('msg invalid'), findsOneWidget);
    await t.enterText(find.byType(TextField), '222222');
    await t.pump();
    await t.tap(find.widgetWithText(FilledButton, 'Confirm'));
    await t.pumpAndSettle();

    expect(codes, [null, '111111', '222222']);
    expect(out, ['saved']);
  });

  testWidgets('cancel returns null and sends nothing more', (t) async {
    final codes = <String?>[];
    final out = <String?>[];
    await pumpRunner(t, (c) async {
      codes.add(c);
      throw needs('code_required');
    }, out);
    await t.tap(find.text('Cancel'));
    await t.pumpAndSettle();
    expect(codes, [null]);
    expect(out, [null]);
  });

  testWidgets('not linked yet: offers setup; "Not now" cancels', (t) async {
    final out = <String?>[];
    await pumpRunner(t, (c) async => throw needs('setup_required'), out);
    expect(find.text('Google Authenticator needed'), findsOneWidget);
    await t.tap(find.text('Not now'));
    await t.pumpAndSettle();
    expect(out, [null]);
  });

  testWidgets('other errors are passed on', (t) async {
    Object? caught;
    await t.pumpWidget(MaterialApp(
      home: Builder(
        builder: (context) => TextButton(
          onPressed: () async {
            try {
              await withTwoFactor<String>(
                  context, ApiClient(), (c) async => throw ApiException(422, 'Bad rate'));
            } catch (e) {
              caught = e;
            }
          },
          child: const Text('run'),
        ),
      ),
    ));
    await t.tap(find.text('run'));
    await t.pumpAndSettle();
    expect((caught as ApiException).message, 'Bad rate');
  });
}
