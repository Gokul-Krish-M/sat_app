import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/salary/salary_models.dart';
import 'package:attendance_app/salary/salary_slip_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

final current = SalaryConfig.fromJson({
  'daily_wage': '830.000',
  'shift_hours': '10.00',
  'transport': '2000.00',
  'ot_rate': '103.750',
  'sunday_rate': '200.000',
  'holiday_rate': '200.000',
  'sunday_eligible': true,
  'holiday_eligible': false,
});

Future<void> pump(WidgetTester t, {SalaryConfig? config, Size size = const Size(411, 891),
    double font = 1}) async {
  t.view.physicalSize = size;
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  await t.pumpWidget(MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(size: size, textScaler: TextScaler.linear(font)),
      child: RatesScreen(api: ApiClient(), userId: 2, name: 'Krish', current: config),
    ),
  ));
}

FilledButton saveButton(WidgetTester t) =>
    t.widget<FilledButton>(find.byWidgetPredicate((w) => w is FilledButton));

void main() {
  testWidgets('shows the current shift and rates', (t) async {
    await pump(t, config: current);
    expect(find.text('Rates & shift'), findsOneWidget);
    expect(find.widgetWithText(TextField, '10'), findsOneWidget); // shift hours
    expect(find.text('Daily wage (per 10 h shift)'), findsOneWidget);
    expect(find.text('About ₹83.00 per hour'), findsOneWidget);
    expect(saveButton(t).onPressed, isNotNull);
  });

  testWidgets('new on the payroll: 8 h default, needs a wage', (t) async {
    await pump(t);
    expect(find.text('Add to payroll'), findsNWidgets(2)); // title + button
    expect(find.widgetWithText(TextField, '8'), findsOneWidget);
    expect(saveButton(t).onPressed, isNull); // wage and OT rate are empty
  });

  testWidgets('shift must be 1 to 24 hours', (t) async {
    await pump(t, config: current);
    final shift = find.widgetWithText(TextField, '10');
    for (final (v, msg) in [('0.5', 'At least 1'), ('25', 'Max 24'), ('8.555', 'Max 2 decimals')]) {
      await t.enterText(shift.evaluate().isEmpty ? find.byType(TextField).first : shift, v);
      await t.pump();
      expect(find.text(msg), findsOneWidget, reason: v);
      expect(saveButton(t).onPressed, isNull, reason: v);
    }
  });

  for (final font in const [1.0, 2.0]) {
    testWidgets('no overflow on a small phone, font x$font', (t) async {
      await pump(t, config: current, size: const Size(320, 640), font: font);
      await t.drag(find.byType(ListView), const Offset(0, -3000));
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
    });
  }
}
