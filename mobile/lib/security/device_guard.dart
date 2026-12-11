import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

const _channel = MethodChannel('sat/device');

/// Release builds on Android refuse to run with Developer options on: they let fake GPS
/// apps move the phone into an office. Debug builds (testing) skip the check.
bool get deviceChecksEnabled => !kDebugMode && Platform.isAndroid;

Future<bool> developerModeOn() async {
  if (!deviceChecksEnabled) return false;
  try {
    return await _channel.invokeMethod<bool>('developerMode') ?? false;
  } on PlatformException {
    return false;
  } on MissingPluginException {
    return false;
  }
}

Future<void> openDeveloperSettings() async {
  try {
    await _channel.invokeMethod<bool>('openDeveloperSettings');
  } catch (_) {}
}

/// Shows [child], or a "turn off Developer options" screen while they are on. Checks
/// again whenever the app comes back to the front (e.g. from Settings).
class DeveloperModeGate extends StatefulWidget {
  const DeveloperModeGate(
      {super.key,
      required this.child,
      this.check = developerModeOn,
      this.openSettings = openDeveloperSettings});
  final Widget child;
  final Future<bool> Function() check;
  final Future<void> Function() openSettings;

  @override
  State<DeveloperModeGate> createState() => _DeveloperModeGateState();
}

class _DeveloperModeGateState extends State<DeveloperModeGate> with WidgetsBindingObserver {
  bool? _blocked; // null: not checked yet

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _check();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _check();
  }

  Future<void> _check() async {
    final on = await widget.check();
    if (mounted && on != _blocked) setState(() => _blocked = on);
  }

  @override
  Widget build(BuildContext context) {
    return switch (_blocked) {
      null => const Scaffold(body: Center(child: CircularProgressIndicator())),
      false => widget.child,
      true => _BlockedScreen(onOpenSettings: widget.openSettings, onCheck: _check),
    };
  }
}

class _BlockedScreen extends StatelessWidget {
  const _BlockedScreen({required this.onOpenSettings, required this.onCheck});
  final Future<void> Function() onOpenSettings;
  final Future<void> Function() onCheck;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Icon(Icons.developer_mode, size: 72, color: Theme.of(context).colorScheme.error),
              const SizedBox(height: 16),
              Text('Turn off Developer options', style: t.headlineSmall, textAlign: TextAlign.center),
              const SizedBox(height: 12),
              Text(
                'SAT Clock-in does not work while Developer options are on. '
                'Open them, turn off the switch at the top, then come back.',
                style: t.bodyLarge,
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 24),
              FilledButton.icon(
                style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
                icon: const Icon(Icons.settings),
                label: const Text('Open Developer options'),
                onPressed: onOpenSettings,
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(minimumSize: const Size.fromHeight(52)),
                icon: const Icon(Icons.refresh),
                label: const Text('I turned it off'),
                onPressed: onCheck,
              ),
              const SizedBox(height: 16),
              Text(
                'Can\'t find it? Settings → System → Developer options (on some phones: '
                'Settings → Additional settings → Developer options).',
                style: t.bodySmall,
                textAlign: TextAlign.center,
              ),
            ]),
          ),
        ),
      ),
    );
  }
}
