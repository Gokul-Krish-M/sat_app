import 'package:attendance_app/admin/offices_screen.dart';
import 'package:attendance_app/api/api_client.dart';
import 'package:attendance_app/api/models.dart';
import 'package:attendance_app/widgets/search_field.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class FakeOfficeApi extends ApiClient {
  bool liveness = false;
  final List<Office> list = [];
  final saved = <Office>[];
  final deleted = <int>[];

  ClockSettings get _settings => ClockSettings.fromJson({
        'liveness_required': liveness,
        'active_offices': list.where((o) => o.active).length,
      });

  @override
  Future<ClockSettings> clockSettings() async => _settings;

  @override
  Future<ClockSettings> setLivenessRequired(bool on) async {
    liveness = on;
    return _settings;
  }

  @override
  Future<List<Office>> offices() async => List.of(list);

  @override
  Future<Office> saveOffice(Office o) async {
    saved.add(o);
    final out = Office(
        id: o.id ?? list.length + 1,
        name: o.name, lat: o.lat, lng: o.lng, radiusM: o.radiusM, active: o.active);
    list.removeWhere((x) => x.id == out.id);
    list.add(out);
    return out;
  }

  @override
  Future<void> deleteOffice(int id) async {
    deleted.add(id);
    list.removeWhere((o) => o.id == id);
  }
}

Future<FakeOfficeApi> pump(WidgetTester t,
    {Size size = const Size(411, 891), double font = 1, FakeOfficeApi? api}) async {
  t.view.physicalSize = size;
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  api ??= FakeOfficeApi();
  await t.pumpWidget(MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(size: size, textScaler: TextScaler.linear(font)),
      child: OfficesScreen(api: api, locate: () async => (11.0168441, 76.9558321, 12.4)),
    ),
  ));
  await t.pumpAndSettle();
  return api;
}

Finder field(String label) => find.widgetWithText(TextField, label);

void main() {
  testWidgets('no office: anywhere; the blink/smile switch saves', (t) async {
    final api = await pump(t);
    expect(find.textContaining('Off: no active office'), findsOneWidget);
    expect(find.textContaining('Off: staff just look at the camera'), findsOneWidget);
    await t.tap(find.byType(Switch));
    await t.pumpAndSettle();
    expect(api.liveness, isTrue);
    expect(find.textContaining('On: staff blink or smile'), findsOneWidget);
  });

  testWidgets('add an office from the current location', (t) async {
    final api = await pump(t);
    await t.tap(find.text('Add office'));
    await t.pumpAndSettle();
    await t.enterText(field('Office name'), 'Main office');
    await t.tap(find.text('Use my current location'));
    await t.pumpAndSettle();
    expect(find.text('11.016844'), findsOneWidget);
    expect(find.text('76.955832'), findsOneWidget);
    expect(find.textContaining('about 12 m'), findsOneWidget);
    await t.enterText(field('Radius'), '150');
    await t.tap(find.widgetWithText(FilledButton, 'Add office'));
    await t.pumpAndSettle();
    final o = api.saved.single;
    expect((o.name, o.lat, o.lng, o.radiusM, o.active),
        ('Main office', 11.016844, 76.955832, 150, true));
    // Back on the list, the location check is on
    expect(find.text('Main office'), findsOneWidget);
    expect(find.textContaining('Within 150 m'), findsOneWidget);
    expect(find.textContaining('On: clock-in only within'), findsOneWidget);
  });

  testWidgets('coordinates pasted from Google Maps are split; bad values are refused',
      (t) async {
    final api = await pump(t);
    await t.tap(find.text('Add office'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Add office'));
    await t.pumpAndSettle();
    expect(find.text('Enter a name'), findsOneWidget);
    expect(find.text('Latitude: a number from -90 to 90'), findsOneWidget);
    expect(api.saved, isEmpty);

    await t.enterText(field('Latitude'), '11.0168, 76.9558');
    await t.pumpAndSettle();
    expect(find.text('11.0168'), findsOneWidget);
    expect(find.text('76.9558'), findsOneWidget);
    await t.enterText(field('Radius'), '5');
    await t.enterText(field('Office name'), 'Factory');
    await t.tap(find.widgetWithText(FilledButton, 'Add office'));
    await t.pumpAndSettle();
    expect(find.text('From 20 to 5000 metres'), findsOneWidget);
    expect(api.saved, isEmpty);
  });

  testWidgets('edit, switch off, delete', (t) async {
    final api = FakeOfficeApi()
      ..list.add(const Office(id: 7, name: 'Main office', lat: 11, lng: 76, radiusM: 100));
    await pump(t, api: api);
    await t.tap(find.text('Main office'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(SwitchListTile, 'In use'));
    await t.tap(find.widgetWithText(FilledButton, 'Save'));
    await t.pumpAndSettle();
    expect(api.saved.single.active, isFalse);
    expect(find.textContaining('Not in use'), findsOneWidget);
    expect(find.textContaining('Off: no active office'), findsOneWidget);

    await t.tap(find.text('Main office'));
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('Delete office'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Delete'));
    await t.pumpAndSettle();
    expect(api.deleted, [7]);
    expect(find.text('Main office'), findsNothing);
  });

  for (final font in const [1.0, 2.0]) {
    testWidgets('no overflow on a small phone, font x$font', (t) async {
      final api = FakeOfficeApi()
        ..list.add(const Office(
            id: 1, name: 'A very long office name for the head office building', lat: 11,
            lng: 76, radiusM: 1500));
      await pump(t, size: const Size(320, 640), font: font, api: api);
      expect(t.takeException(), isNull);
      await t.scrollUntilVisible(find.textContaining('A very long office'), 200);
      await t.tap(find.textContaining('A very long office'));
      await t.pumpAndSettle();
      expect(find.text('Edit office'), findsOneWidget);
      await t.dragUntilVisible(
          find.text('In use'), find.byType(ListView).last, const Offset(0, -200));
      expect(t.takeException(), isNull);
    });
  }

  test('search matches any field, ignoring case', () {
    expect(matchesQuery('', ['Asha']), isTrue);
    expect(matchesQuery('ash', ['Asha', 'EMP001']), isTrue);
    expect(matchesQuery('emp00', ['Asha', 'EMP001']), isTrue);
    expect(matchesQuery('98765', ['Asha', 'EMP001', '9876543210']), isTrue);
    expect(matchesQuery('bala', ['Asha', 'EMP001', null]), isFalse);
  });

  testWidgets('search box reports text and clears', (t) async {
    final seen = <String>[];
    await t.pumpWidget(MaterialApp(
      home: Scaffold(
        appBar: AppBar(bottom: SearchBarBottom(hint: 'Search', onChanged: seen.add)),
      ),
    ));
    await t.enterText(find.byType(TextField), ' asha ');
    await t.pump();
    await t.tap(find.byTooltip('Clear'));
    await t.pump();
    expect(seen, ['asha', '']);
  });
}
