import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/api/models.dart';
import 'package:attendance_app/auth/session.dart';
import 'package:attendance_app/clock/employee_home.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> userJson() => {
      'id': 3, 'emp_code': 'EMP002', 'name': 'Gokul', 'mobile': '9042348302',
      'role': 'employee', 'has_phone': true, 'active': true, 'enrolled': true,
    };

Map<String, dynamic> deviceJson() => {
      'id': 7, 'is_shared': false, 'owner_user_id': 3,
      'registered_at': '2026-12-11T05:49:06Z',
    };

String at(int h, int m) {
  final n = DateTime.now();
  return DateTime(n.year, n.month, n.day, h, m).toIso8601String();
}

AttendanceEvent ev(String type, int h, int m) => AttendanceEvent.fromJson(
    {'id': h * 60 + m, 'type': type, 'status': 'accepted', 'ts': at(h, m)});

class FakeHomeApi extends ApiClient {
  FakeHomeApi(this.events);
  List<AttendanceEvent> events;

  @override
  Future<LoginInfo> me() async => LoginInfo.fromJson(
      {'token': '', 'user': userJson(), 'device': deviceJson(), 'can_clock': true});

  @override
  Future<List<AttendanceEvent>> myToday() async => events;

  @override
  Future<ClockStatus> myStatus() async =>
      ClockStatus(events.isNotEmpty && events.last.type == 'IN',
          events.isEmpty ? null : events.last.ts);

  @override
  Future<AttendanceHistory> myHistory(DateTime from, DateTime to) async =>
      AttendanceHistory.fromJson({
        'user_id': 3, 'emp_code': 'EMP002', 'name': 'Gokul',
        'from_date': '2026-12-01', 'to_date': '2026-12-11', 'regular_hours_per_day': 8,
        'days_present': 0, 'days_absent': 0, 'total_hours': 0, 'regular_hours': 0,
        'overtime_hours': 0, 'days': [],
      });
}

class FakeHomeSession extends Session {
  FakeHomeSession(List<AttendanceEvent> events) : fake = FakeHomeApi(events) {
    user = AppUser.fromJson(userJson());
    device = AppDevice.fromJson(deviceJson());
  }
  final FakeHomeApi fake;

  @override
  ApiClient get api => fake;
}

Future<void> pumpHome(WidgetTester t, List<AttendanceEvent> events,
    {Size size = const Size(411, 891), double textScale = 1}) async {
  t.view.physicalSize = size;
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  await t.pumpWidget(MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale)),
      child: EmployeeHome(session: FakeHomeSession(events)),
    ),
  ));
  await t.pump();
  await t.pump();
}

Color? buttonColor(WidgetTester t) {
  final b = t.widget<FilledButton>(find.ancestor(
      of: find.textContaining('CLOCK'), matching: find.byType(FilledButton)));
  return b.style!.backgroundColor!.resolve({});
}

void main() {
  test('sessions: clock out for an errand and back in', () {
    final s = sessionsOf([ev('IN', 9, 0), ev('OUT', 11, 0), ev('IN', 11, 30), ev('OUT', 13, 0)]);
    expect(s.length, 2);
    final now = DateTime.now();
    expect(s.fold(Duration.zero, (a, w) => a + w.worked(now)), const Duration(hours: 3, minutes: 30));
    expect(fmtDuration(const Duration(hours: 3, minutes: 5)), '3 h 05 min');
    expect(fmtDuration(const Duration(minutes: 45)), '45 min');
    // An OUT first thing in the morning closes last night's shift
    expect(sessionsOf([ev('OUT', 6, 0)]).single.inTime, isNull);
  });

  testWidgets('not clocked in: green CLOCK IN', (t) async {
    await pumpHome(t, []);
    expect(find.text('CLOCK IN'), findsOneWidget);
    expect(find.text('Not clocked in yet today'), findsOneWidget);
    expect(buttonColor(t), Colors.green.shade700);
  });

  testWidgets('clocked in: red CLOCK OUT with the time', (t) async {
    await pumpHome(t, [ev('IN', 0, 1)]);
    expect(find.text('CLOCK OUT'), findsOneWidget);
    expect(find.text('You are clocked in'), findsOneWidget);
    expect(find.textContaining('Since 12:01'), findsOneWidget);
    expect(buttonColor(t), Colors.red.shade700);
  });

  testWidgets('back from a break: clock in again, worked time adds up', (t) async {
    await pumpHome(t, [ev('IN', 0, 0), ev('OUT', 0, 30), ev('IN', 0, 40), ev('OUT', 0, 50)]);
    expect(find.text('CLOCK IN'), findsOneWidget);
    expect(find.text('You are clocked out'), findsOneWidget);
    expect(find.textContaining('Clock in again'), findsOneWidget);
    expect(find.textContaining('Worked today: 40 min'), findsOneWidget);
  });

  testWidgets('no overflow on a small phone with large text', (t) async {
    await pumpHome(t, [ev('IN', 0, 0), ev('OUT', 0, 30), ev('IN', 0, 40)],
        size: const Size(320, 640), textScale: 2);
    expect(t.takeException(), isNull);
  });
}
