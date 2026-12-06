import 'dart:typed_data';

import 'package:attendance_app/admin/import_attendance_screen.dart';
import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/api/models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> row(int index, String name, String status,
        {String? code,
        int days = 0,
        List<Map<String, dynamic>> issues = const [],
        List<String> other = const [],
        List<int> fixed = const []}) =>
    {
      'index': index, 'name': name, 'status': status, 'emp_code': code, 'days': days,
      'hours': '289.17', 'shifts': days, 'overtime': '73.17',
      'warnings': [for (final i in issues) 'Day ${i['day']}: ${i['message']}', ...other],
      'issues': issues, 'fixed': fixed,
    };

const mismatch = {
  'day': 28, 'in_time': '10:15 am', 'out_time': '6:15 pm', 'diff': '9.00',
  'message': '10:15 am to 6:15 pm is 8.00 h but diff says 9.00; the times were used',
};

class FakeImportApi extends ApiClient {
  final calls = <(bool apply, bool createMissing)>[];
  final sentFixes = <List<Map<String, Object>>>[];

  @override
  Future<ImportResult> importAttendance(int year, int month, Uint8List csv, String filename,
      {bool apply = false,
      bool createMissing = false,
      List<Map<String, Object>> fixes = const [],
      String? totp}) async {
    calls.add((apply, createMissing));
    sentFixes.add(fixes);
    final fixed = fixes.any((f) => f['row'] == 0 && f['day'] == 28);
    return ImportResult.fromJson({
      'year': year, 'month': month, 'applied': apply, 'days': 27,
      'warnings': ['Day 32 is not in November 2026; those columns were ignored'],
      'rows': [
        row(0, 'A VERY LONG EMPLOYEE NAME FROM THE SHEET WITH INITIALS', 'matched',
            code: 'EMP001', days: 27,
            issues: fixed ? [] : [mismatch],
            other: ['Day 3: already has check-ins from the app, skipped'],
            fixed: fixed ? [28] : []),
        row(1, 'RAMLAL', createMissing ? 'new' : 'not_found'),
        row(2, 'RAMESH', 'ambiguous'),
      ],
    });
  }
}

Future<FakeImportApi> pump(WidgetTester t, {Size size = const Size(411, 891), double font = 1}) async {
  t.view.physicalSize = size;
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final api = FakeImportApi();
  await t.pumpWidget(MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(size: size, textScaler: TextScaler.linear(font)),
      child: Builder(
        builder: (c) => Scaffold(
          body: Center(
            child: TextButton(
              onPressed: () => Navigator.of(c).push(MaterialPageRoute(
                  builder: (_) => ImportAttendanceScreen(
                      api: api,
                      pickCsv: () async => ('attendance - Sheet1.csv', Uint8List(3))))),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ),
  ));
  await t.tap(find.text('open'));
  await t.pumpAndSettle();
  return api;
}

void main() {
  testWidgets('choosing a file previews it; nothing is saved', (t) async {
    final api = await pump(t);
    expect(find.text('Import'), findsOneWidget);
    await t.tap(find.text('Choose CSV file'));
    await t.pumpAndSettle();
    expect(api.calls, [(false, false)]);
    expect(find.text('attendance - Sheet1.csv'), findsOneWidget);
    expect(find.text('27 days to import'), findsOneWidget);
    expect(find.text('Import 27 days'), findsOneWidget);
    await t.scrollUntilVisible(find.text('Not found'), 200);
    await t.scrollUntilVisible(find.text('Same name twice'), 200);

    // Turning on "add missing names" checks again
    await t.drag(find.byType(ListView), const Offset(0, 2000));  // back to the top
    await t.pumpAndSettle();
    await t.tap(find.byType(Switch));
    await t.pumpAndSettle();
    expect(api.calls.last, (false, true));
    await t.scrollUntilVisible(find.text('New employee'), 200);
  });

  testWidgets('import asks to confirm, then saves and closes', (t) async {
    final api = await pump(t);
    await t.tap(find.text('Choose CSV file'));
    await t.pumpAndSettle();
    await t.tap(find.text('Import 27 days'));
    await t.pumpAndSettle();
    expect(find.textContaining('Check-ins made in the app are kept'), findsOneWidget);
    await t.tap(find.widgetWithText(FilledButton, 'Import'));
    await t.pumpAndSettle();
    expect(api.calls.last.$1, isTrue);
    expect(find.byType(ImportAttendanceScreen), findsNothing);
    expect(find.textContaining('Imported 27 days'), findsOneWidget);
  });

  testWidgets('a flagged day is fixed in the app and re-checked', (t) async {
    final api = await pump(t);
    await t.tap(find.text('Choose CSV file'));
    await t.pumpAndSettle();
    // Fixable notes are open; notes that can't be fixed have no button
    expect(find.text('2 notes'), findsOneWidget);
    expect(find.text('Fix'), findsOneWidget);
    await t.ensureVisible(find.text('Fix'));
    await t.pumpAndSettle();
    await t.tap(find.text('Fix'));
    await t.pumpAndSettle();
    // Starts from the file's times
    expect(find.text('10:15 am'), findsOneWidget);
    expect(find.text('6:15 pm'), findsOneWidget);
    expect(find.text('8.00 hours'), findsOneWidget);
    await t.tap(find.text('Use these times'));
    await t.pumpAndSettle();
    expect(api.sentFixes.last, [
      {'row': 0, 'day': 28, 'in': '10:15 am', 'out': '6:15 pm'}
    ]);
    expect(find.text('Fixed in the app: day 28'), findsOneWidget);
    expect(find.text('Fix'), findsNothing);

    // The import sends the fixes too
    await t.tap(find.text('Import 27 days'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Import'));
    await t.pumpAndSettle();
    expect(api.calls.last.$1, isTrue);
    expect(api.sentFixes.last, hasLength(1));
  });

  testWidgets('undo and absent', (t) async {
    final api = await pump(t);
    await t.tap(find.text('Choose CSV file'));
    await t.pumpAndSettle();
    await t.ensureVisible(find.text('Fix'));
    await t.pumpAndSettle();
    await t.tap(find.text('Fix'));
    await t.pumpAndSettle();
    await t.tap(find.text('Absent'));
    await t.pumpAndSettle();
    expect(api.sentFixes.last.single, {'row': 0, 'day': 28, 'in': '', 'out': ''});
    await t.tap(find.text('Undo'));
    await t.pumpAndSettle();
    expect(api.sentFixes.last, isEmpty);
    expect(find.text('Fix'), findsOneWidget);
  });

  test('sheet times', () {
    expect(sheetTime('7:00 pm'), const TimeOfDay(hour: 19, minute: 0));
    expect(sheetTime('12:30 am'), const TimeOfDay(hour: 0, minute: 30));
    expect(sheetTime('21:14:00'), const TimeOfDay(hour: 21, minute: 14));
    expect(sheetTime('abc'), isNull);
    expect(sheetFormat(const TimeOfDay(hour: 0, minute: 5)), '12:05 am');
    expect(sheetFormat(const TimeOfDay(hour: 19, minute: 0)), '7:00 pm');
  });

  for (final font in const [1.0, 2.0]) {
    testWidgets('no overflow on a small phone, font x$font', (t) async {
      await pump(t, size: const Size(320, 640), font: font);
      await t.tap(find.byIcon(Icons.upload_file));
      await t.pumpAndSettle();
      await t.scrollUntilVisible(find.textContaining('diff says 9.00'), 200);
      await t.ensureVisible(find.text('Fix'));
      await t.pumpAndSettle();
      await t.tap(find.text('Fix'));
      await t.pumpAndSettle();
      expect(find.text('Use these times'), findsOneWidget);
      expect(t.takeException(), isNull);
      await t.tap(find.text('Cancel'));
      await t.pumpAndSettle();
      await t.scrollUntilVisible(find.text('Same name twice'), 200);
      expect(t.takeException(), isNull);
    });
  }
}
