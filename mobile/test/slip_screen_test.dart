import 'dart:typed_data';

import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/salary/salary_models.dart';
import 'package:attendance_app/salary/salary_slip_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'rates_screen_test.dart' show current;

Map<String, dynamic> line(String key, String label, String? q, String? r, String amount) => {
      'key': key, 'label': label, 'quantity': q, 'rate': r, 'amount': amount,
      'auto_quantity': q, 'auto_rate': r, 'auto_amount': amount, 'edited': <String>[],
    };

Map<String, dynamic> slipJson(String status) => {
      'user_id': 2, 'year': 2026, 'month': 12, 'emp_code': 'EMP001',
      'name': 'A Very Long Employee Name For Testing', 'status': status,
      'total': '123456.88', 'amount_in_words': 'Rupees ...',
      'slip_date': '2026-12-04',
      'lines': [
        line('days', 'Basic Pay', '26', '12345.875', '320992.75'),
        line('transport', 'Transport', null, null, '2000.00'),
        line('holidays', 'National Holidays', '1', '200.000', '200.00'),
        line('sundays', 'Sundays', '2', '200.000', '400.00'),
        line('overtime', 'Over Time', '123.5', '103.750', '12813.13'),
      ],
      'config': {
        'daily_wage': '12345.875', 'shift_hours': '10.00', 'transport': '2000.00',
        'ot_rate': '103.750', 'sunday_rate': '200.000', 'holiday_rate': '200.000',
        'sunday_eligible': true, 'holiday_eligible': true,
      },
      'summary': {
        'days_worked': 28, 'shifts': 26, 'total_hours': '283.50', 'overtime_hours': '123.50',
        'sundays_worked': 2, 'holidays_worked': 1, 'missing_out_days': 1,
      },
      'days': [
        {'day': '2026-12-01', 'first_in': '2026-12-01T03:30:00', 'last_out': '2026-12-01T14:00:00',
         'worked_hours': '10.50', 'shifts': 1, 'overtime_hours': '0.50', 'is_sunday': false,
         'is_holiday': false, 'holiday_name': '', 'missing_out': false},
      ],
      'warnings': ['1 day(s) without a clock-out: those hours are not counted.'],
      'finalized_at': status == 'finalized' ? '2026-12-04T10:00:00' : null,
    };

class FakeApi extends ApiClient {
  FakeApi(this.status);
  final String status;
  @override
  Future<SalarySlip> salarySlip(int userId, int year, int month) async =>
      SalarySlip.fromJson(slipJson(status));
}

void main() {
  final emp = SalaryEmployee.fromJson({
    'user_id': 2, 'emp_code': 'EMP001', 'name': 'A Very Long Employee Name For Testing',
    'active': true, 'config': {
      'daily_wage': current.dailyWage, 'shift_hours': current.shiftHours,
      'transport': current.transport, 'ot_rate': current.otRate,
      'sunday_rate': current.sundayRate, 'holiday_rate': current.holidayRate,
      'sunday_eligible': current.sundayEligible, 'holiday_eligible': current.holidayEligible,
    },
  });

  for (final status in const ['draft', 'finalized']) {
    for (final size in const [Size(320, 640), Size(411, 891)]) {
      for (final font in const [1.0, 1.6]) {
        testWidgets('$status slip: no overflow at ${size.width}, font x$font', (t) async {
          t.view.physicalSize = size;
          t.view.devicePixelRatio = 1;
          addTearDown(t.view.reset);
          await t.pumpWidget(MaterialApp(
            home: MediaQuery(
              data: MediaQueryData(size: size, textScaler: TextScaler.linear(font)),
              child: SalarySlipScreen(api: FakeApi(status), employee: emp),
            ),
          ));
          await t.pumpAndSettle();
          expect(find.text('NET PAY'), findsOneWidget);
          await t.scrollUntilVisible(find.text('10 h'), 100,
              scrollable: find.byType(Scrollable).first); // shift in the rates card
          expect(find.text('Finalize'), status == 'draft' ? findsOneWidget : findsNothing);
          expect(find.text('Download payslip'),
              status == 'finalized' ? findsOneWidget : findsNothing);
          await t.drag(find.byType(ListView), const Offset(0, -4000));
          await t.pumpAndSettle();
          expect(t.takeException(), isNull);
        });
      }
    }
  }

  testWidgets('download asks the server for that slip\'s PDF', (t) async {
    final api = PdfApi();
    await t.pumpWidget(MaterialApp(home: SalarySlipScreen(api: api, employee: emp)));
    await t.pumpAndSettle();
    await t.tap(find.text('Download payslip'));
    await t.pumpAndSettle();
    final slip = SalarySlip.fromJson(slipJson('finalized'));
    expect(api.calls, ['${slip.userId}/${slip.year}/${slip.month}']);
  });

  testWidgets('a draft with hand-typed values says so and can be reset', (t) async {
    final api = EditedDraftApi();
    await t.pumpWidget(MaterialApp(home: SalarySlipScreen(api: api, employee: emp)));
    await t.pumpAndSettle();
    expect(find.text('This draft has values typed in by hand'), findsOneWidget);
    expect(find.textContaining('Basic Pay quantity: 1 (calculated 26)'),
        findsOneWidget);
    await t.tap(find.text('Use calculated values'));
    await t.pumpAndSettle();
    await t.scrollUntilVisible(find.widgetWithText(TextField, '26'), 100,
        scrollable: find.byType(Scrollable).first);
    expect(find.widgetWithText(TextField, '26'), findsOneWidget);
  });
}

class PdfApi extends FakeApi {
  PdfApi() : super('finalized');
  final calls = <String>[];
  @override
  Future<(String, Uint8List)> salarySlipPdf(int userId, int year, int month) async {
    calls.add('$userId/$year/$month');
    return ('salary_slip_EMP001_December_2026.pdf', Uint8List.fromList('%PDF-1.4'.codeUnits));
  }
}

class EditedDraftApi extends FakeApi {
  EditedDraftApi() : super('draft');
  @override
  Future<SalarySlip> salarySlip(int userId, int year, int month) async {
    final j = slipJson('draft');
    final days = (j['lines'] as List).first as Map<String, dynamic>;
    days['quantity'] = '1';
    days['amount'] = '12345.88';
    days['edited'] = ['quantity'];
    return SalarySlip.fromJson(j);
  }
}
