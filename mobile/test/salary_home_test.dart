import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/auth/session.dart';
import 'package:attendance_app/salary/salary_home.dart';
import 'package:attendance_app/salary/salary_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'slip_screen_test.dart' show slipJson;

class FakeApi extends ApiClient {
  int calls = 0;
  @override
  Future<SalarySlip> salarySlip(int userId, int year, int month) async =>
      SalarySlip.fromJson(slipJson('draft'));
  @override
  Future<List<SalaryEmployee>> salaryEmployees() async {
    calls++;
    return [
      SalaryEmployee.fromJson({
        'user_id': 2, 'emp_code': 'EMP001', 'name': 'Krish', 'active': true,
        'config': {
          'daily_wage': '830.000', 'shift_hours': '8.00', 'transport': '0.00',
          'ot_rate': '62.500', 'sunday_rate': '200.000', 'holiday_rate': '200.000',
          'sunday_eligible': true, 'holiday_eligible': true,
        },
      }),
      SalaryEmployee.fromJson({
        'user_id': 3, 'emp_code': 'EMP002', 'name': 'Gokul', 'active': true,
        'config': {
          'daily_wage': '700.000', 'shift_hours': '8.00', 'transport': '0.00',
          'ot_rate': '60.000', 'sunday_rate': '200.000', 'holiday_rate': '200.000',
          'sunday_eligible': true, 'holiday_eligible': true,
        },
      }),
    ];
  }
}

/// Like AdminHome: tabs in an IndexedStack, Salary told when it becomes visible.
class Tabs extends StatefulWidget {
  const Tabs({super.key, required this.api});
  final FakeApi api;
  @override
  State<Tabs> createState() => _TabsState();
}

class _TabsState extends State<Tabs> {
  int tab = 0;
  @override
  Widget build(BuildContext context) => Scaffold(
        body: IndexedStack(index: tab, children: [
          const Center(child: Text('Attendance')),
          SalaryHome(session: Session(), api: widget.api, visible: tab == 1),
        ]),
        bottomNavigationBar: NavigationBar(
          selectedIndex: tab,
          onDestinationSelected: (i) => setState(() => tab = i),
          destinations: const [
            NavigationDestination(icon: Icon(Icons.today), label: 'Attendance'),
            NavigationDestination(icon: Icon(Icons.currency_rupee), label: 'Salary'),
          ],
        ),
      );
}

void main() {
  testWidgets('search the payroll by name or EMP number', (t) async {
    await t.pumpWidget(MaterialApp(home: Tabs(api: FakeApi())));
    await t.tap(find.text('Salary'));
    await t.pumpAndSettle();
    expect(find.text('Krish'), findsOneWidget);
    expect(find.text('Gokul'), findsOneWidget);
    await t.enterText(find.byType(TextField), 'gok');
    await t.pumpAndSettle();
    expect(find.text('Krish'), findsNothing);
    expect(find.text('Gokul'), findsOneWidget);
    await t.enterText(find.byType(TextField), 'emp001');
    await t.pumpAndSettle();
    expect(find.text('Krish'), findsOneWidget);
    expect(find.text('Gokul'), findsNothing);
    await t.enterText(find.byType(TextField), 'zzz');
    await t.pumpAndSettle();
    expect(find.text('No match.'), findsOneWidget);
  });

  testWidgets('switching to the Salary tab shows the payroll and reloads it', (t) async {
    final api = FakeApi();
    await t.pumpWidget(MaterialApp(home: Tabs(api: api)));
    await t.pumpAndSettle();
    await t.tap(find.text('Salary'));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(find.text('Krish'), findsOneWidget);
    await t.tap(find.text('Attendance').last);
    await t.pumpAndSettle();
    await t.tap(find.text('Salary'));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(api.calls, greaterThanOrEqualTo(2));
  });
  testWidgets('open an employee\'s slip and go back', (t) async {
    final api = FakeApi();
    await t.pumpWidget(MaterialApp(home: Tabs(api: api)));
    await t.tap(find.text('Salary'));
    await t.pumpAndSettle();
    await t.tap(find.text('Krish'));
    await t.pumpAndSettle();
    expect(find.text('NET PAY'), findsOneWidget);
    expect(t.takeException(), isNull);
    await t.pageBack();
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(find.text('Krish'), findsOneWidget);
  });
}
