import 'package:attendance_app/security/device_guard.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Future<void> pumpGate(WidgetTester t, bool Function() on, List<String> opened,
    {Size size = const Size(411, 891), double textScale = 1}) async {
  t.view.physicalSize = size;
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  await t.pumpWidget(MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale)),
      child: DeveloperModeGate(
        check: () async => on(),
        openSettings: () async => opened.add('dev'),
        child: const Text('the app'),
      ),
    ),
  ));
  await t.pumpAndSettle();
}

void main() {
  testWidgets('developer options off: the app opens', (t) async {
    await pumpGate(t, () => false, []);
    expect(find.text('the app'), findsOneWidget);
  });

  testWidgets('developer options on: blocked, opens settings, opens app once off', (t) async {
    var on = true;
    final opened = <String>[];
    await pumpGate(t, () => on, opened);
    expect(find.text('the app'), findsNothing);
    expect(find.text('Turn off Developer options'), findsOneWidget);

    await t.tap(find.text('Open Developer options'));
    expect(opened, ['dev']);

    await t.tap(find.text('I turned it off'));
    await t.pumpAndSettle();
    expect(find.text('Turn off Developer options'), findsOneWidget); // still on

    on = false; // switched off in Settings, then back to the app
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await t.pumpAndSettle();
    expect(find.text('the app'), findsOneWidget);
  });

  testWidgets('blocked screen fits a small phone with large text', (t) async {
    await pumpGate(t, () => true, [], size: const Size(320, 640), textScale: 2);
    expect(t.takeException(), isNull);
  });

  test('checks are skipped in debug builds (tests run in debug)', () async {
    expect(deviceChecksEnabled, isFalse);
    expect(await developerModeOn(), isFalse);
  });
}
