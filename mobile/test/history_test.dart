import 'package:attendance_app/api/models.dart';
import 'package:attendance_app/widgets/day_stats.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('fmtHours', () {
    expect(fmtHours(null), '-');
    expect(fmtHours(8), '8h');
    expect(fmtHours(10.5), '10h 30m');
    expect(fmtHours(2.25), '2h 15m');
    expect(fmtHours(0), '0h');
  });

  test('AttendanceHistory parses the /attendance/me/history response', () {
    final h = AttendanceHistory.fromJson({
      'user_id': 2,
      'emp_code': 'EMP001',
      'name': 'Asha',
      'from_date': '2026-11-01',
      'to_date': '2026-11-27',
      'regular_hours_per_day': 8.0,
      'days_present': 2,
      'days_absent': 1,
      'total_hours': 18.5,
      'regular_hours': 16,
      'overtime_hours': 2.5,
      'days': [
        {
          'date': '2026-11-27',
          'status': 'still_in',
          'in_time': '2026-11-27T09:00:00+05:30',
          'out_time': null,
          'hours': null,
          'regular_hours': null,
          'overtime_hours': null,
        },
        {
          'date': '2026-11-26',
          'status': 'present',
          'in_time': '2026-11-26T09:00:00+05:30',
          'out_time': '2026-11-26T19:30:00+05:30',
          'hours': 10.5,
          'regular_hours': 8,
          'overtime_hours': 2.5,
        },
      ],
    });
    expect(h.name, 'Asha');
    expect(h.overtimeHours, 2.5);
    expect(h.regularHours, 16.0); // int in JSON -> double
    expect(h.days.first.status, 'still_in');
    expect(h.days.first.hours, isNull);
    expect(h.days[1].date, DateTime(2026, 11, 26));
    expect(h.days[1].overtimeHours, 2.5);
    expect(h.days[1].outTime!.isUtc, isFalse); // shown in local time
  });

  test('DayRow exposes the same stats as history', () {
    final r = DayRow.fromJson({
      'user_id': 1,
      'emp_code': 'EMP001',
      'name': 'Asha',
      'has_phone': true,
      'in_time': '2026-11-26T09:00:00+05:30',
      'out_time': '2026-11-26T19:00:00+05:30',
      'hours': 10.0,
      'regular_hours': 8.0,
      'overtime_hours': 2.0,
      'status': 'present',
      'in_device_owner': 'Asha',
      'out_device_owner': 'Asha',
      'in_via_other_phone': false,
      'out_via_other_phone': false,
      'photo_url': null,
    });
    expect(r.stats.regularHours, 8.0);
    expect(r.stats.overtimeHours, 2.0);
    expect(r.stats.status, 'present');
  });
}
