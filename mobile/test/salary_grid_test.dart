import 'package:attendance_app/salary/salary_home.dart';
import 'package:attendance_app/salary/salary_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// The payroll list must never overflow ("BOTTOM OVERFLOWED BY n PIXELS"), on a small
/// phone, with long names, at large system font sizes. Flutter tests fail on overflow.
void main() {
  const names = [
    'A. Sundar Raj', 'TD. Vinoth', 'Bahadur', 'K. Nagaraj', 'Vigneswaran', 'Kalidas',
    'Ramasamy', 'Chandra Praba', 'Mukesh Murmu', 'Anil Baskey', 'Munnalal', 'Ramlal',
    'Ramesh', 'Balamurugan', 'A Very Long Employee Name That Needs Two Lines Or More',
  ];
  final employees = [
    for (var i = 0; i < names.length; i++)
      SalaryEmployee.fromJson({
        'user_id': i + 3,
        'emp_code': 'EMP${(i + 3).toString().padLeft(3, '0')}',
        'name': names[i],
        'active': true,
        'config': {
          'daily_wage': '12345.875',
          'transport': '2000.00',
          'ot_rate': '103.750',
          'sunday_rate': '200.000',
          'holiday_rate': '200.000',
          'sunday_eligible': true,
          'holiday_eligible': true,
        },
      }),
  ];

  for (final size in const [Size(320, 640), Size(360, 760), Size(411, 891), Size(800, 1280)]) {
    for (final textScale in const [1.0, 1.3, 1.6, 2.0]) {
      testWidgets('no overflow at ${size.width}x${size.height}, font x$textScale',
          (tester) async {
        tester.view.physicalSize = size;
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        SalaryEmployee? tapped;
        await tester.pumpWidget(MaterialApp(
          home: MediaQuery(
            data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale)),
            child: Scaffold(
                body: PayrollList(employees: employees, onTap: (e) => tapped = e)),
          ),
        ));
        // Scroll through every card so all of them are laid out.
        await tester.drag(find.byType(ListView), const Offset(0, -5000));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        await tester.drag(find.byType(ListView), const Offset(0, 5000));
        await tester.pumpAndSettle();
        // At large fonts the header can push the first row below the screen
        await tester.scrollUntilVisible(find.text('A. Sundar Raj'), 100,
            scrollable: find.byType(Scrollable).first);
        await tester.ensureVisible(find.text('A. Sundar Raj'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('A. Sundar Raj'));
        expect(tapped?.name, 'A. Sundar Raj');
      });
    }
  }
}
