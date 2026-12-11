import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api/api_client.dart';

/// Runs [action], asking for a Google Authenticator code when the server needs one.
///
/// The action is first sent without a code: actions that don't need one (e.g.
/// creating a plain employee) just succeed. If the server answers that a code is
/// needed, the admin is asked for it (or sent to set up the authenticator first)
/// and the action is retried with it. A refused request changes nothing on the server.
///
/// Returns null if the admin cancels. Other errors are rethrown.
Future<T?> withTwoFactor<T>(
  BuildContext context,
  ApiClient api,
  Future<T> Function(String? code) action, {
  String purpose = 'Confirm this change',
}) async {
  String? code;
  String? error;
  while (true) {
    try {
      return await action(code);
    } on ApiException catch (e) {
      switch (e.twoFactor) {
        case 'setup_required':
          if (!context.mounted) return null;
          // The code that linked the authenticator also confirms this change, so the
          // admin isn't asked again (the next code would take up to 30 s to appear).
          final linkCode = await _offerSetup(context, api);
          if (linkCode == null) return null;
          code = linkCode;
          error = null;
          continue;
        case 'code_required':
        case 'invalid':
          if (e.twoFactor == 'invalid') error = e.message;
          if (!context.mounted) return null;
          code = await askTotpCode(context, title: purpose, error: error);
          if (code == null) return null;
          continue;
        default:
          rethrow; // includes "locked" (429): the message says how long to wait
      }
    }
  }
}

/// Dialog asking for the current 6-digit code. Null if cancelled.
Future<String?> askTotpCode(BuildContext context, {String title = 'Confirm', String? error}) {
  return showDialog<String>(
    context: context,
    builder: (_) => _CodeDialog(title: title, error: error),
  );
}

class _CodeDialog extends StatefulWidget {
  const _CodeDialog({required this.title, this.error});
  final String title;
  final String? error;

  @override
  State<_CodeDialog> createState() => _CodeDialogState();
}

class _CodeDialogState extends State<_CodeDialog> {
  final _code = TextEditingController();

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  void _submit() {
    if (_code.text.length == 6) Navigator.pop(context, _code.text);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      icon: const Icon(Icons.verified_user),
      title: Text(widget.title),
      content: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text('Enter the 6-digit code from Google Authenticator.'),
        const SizedBox(height: 12),
        TextField(
          controller: _code,
          autofocus: true,
          keyboardType: TextInputType.number,
          textAlign: TextAlign.center,
          maxLength: 6,
          style: const TextStyle(fontSize: 28, letterSpacing: 8),
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
          onChanged: (_) => setState(() {}),
          onSubmitted: (_) => _submit(),
          decoration: InputDecoration(counterText: '', errorText: widget.error),
        ),
        const SizedBox(height: 8),
        Text('Salary changes on this phone then won\'t ask again for 15 minutes.',
            textAlign: TextAlign.center, style: Theme.of(context).textTheme.bodySmall),
      ]),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
            onPressed: _code.text.length == 6 ? _submit : null, child: const Text('Confirm')),
      ],
    );
  }
}

/// Returns the code that linked the authenticator, or null if not linked.
Future<String?> _offerSetup(BuildContext context, ApiClient api) async {
  final go = await showDialog<bool>(
    context: context,
    builder: (c) => AlertDialog(
      icon: const Icon(Icons.security),
      title: const Text('Google Authenticator needed'),
      content: const Text('Salary and admin changes must be confirmed with a code from '
          'Google Authenticator. Link it now? It takes a minute.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Not now')),
        FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Set up')),
      ],
    ),
  );
  if (go != true || !context.mounted) return null;
  return Navigator.of(context).push<String>(
      MaterialPageRoute(builder: (_) => TwoFactorSetupScreen(api: api)));
}

/// Link (or replace) this admin's Google Authenticator. Pops the linking code when linked.
///
/// At an admin's first login ([secret], [uri] and [onLink] given) the password step is
/// skipped, and the first code is checked by logging in with it ([onLink]).
class TwoFactorSetupScreen extends StatefulWidget {
  const TwoFactorSetupScreen(
      {super.key, required this.api, this.alreadyLinked = false, this.secret, this.uri,
      this.onLink});
  final ApiClient api;
  final bool alreadyLinked;
  final String? secret;
  final String? uri;
  final Future<void> Function(String code)? onLink;

  @override
  State<TwoFactorSetupScreen> createState() => _TwoFactorSetupScreenState();
}

class _TwoFactorSetupScreenState extends State<TwoFactorSetupScreen> {
  final _password = TextEditingController();
  final _oldCode = TextEditingController();
  final _code = TextEditingController();
  late bool _needsOldCode = widget.alreadyLinked;
  late String? _secret = widget.secret, _uri = widget.uri;
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    _password.dispose();
    _oldCode.dispose();
    _code.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() f) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await f();
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        if (e.twoFactor == 'code_required') _needsOldCode = true;
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _start() => _run(() async {
        final (secret, uri) = await widget.api.totpSetup(_password.text,
            code: _needsOldCode && _oldCode.text.isNotEmpty ? _oldCode.text : null);
        if (mounted) {
          setState(() {
            _secret = secret;
            _uri = uri;
          });
        }
      });

  Future<void> _confirm() => _run(() async {
        if (widget.onLink != null) {
          await widget.onLink!(_code.text); // logs in; throws on a wrong code
          if (mounted) Navigator.of(context).pop(_code.text);
          return;
        }
        await widget.api.totpConfirm(_code.text);
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Google Authenticator linked')));
        Navigator.of(context).pop(_code.text);
      });

  Future<void> _openInApp() async {
    final ok = await launchUrl(Uri.parse(_uri!), mode: LaunchMode.externalApplication)
        .catchError((_) => false);
    if (!ok && mounted) {
      setState(() => _error = 'Google Authenticator is not installed on this phone. '
          'Install it from the Play Store, or enter the setup key by hand.');
    }
  }

  // Groups of 4 are easier to type into the authenticator by hand.
  String get _groupedSecret =>
      RegExp('.{1,4}').allMatches(_secret!).map((m) => m.group(0)).join(' ');

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Google Authenticator')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        if (_secret == null) ..._passwordStep() else ..._linkStep(),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ),
      ]),
    );
  }

  List<Widget> _passwordStep() => [
        Text(
            widget.alreadyLinked
                ? 'Move Google Authenticator to a new phone. You need your password and a '
                    'code from the authenticator you use now.'
                : 'Salary changes, holidays, and creating or changing admins need a code from '
                    'Google Authenticator. Enter your password to start.',
            style: Theme.of(context).textTheme.bodyLarge),
        const SizedBox(height: 16),
        TextField(
          controller: _password,
          obscureText: true,
          decoration: const InputDecoration(labelText: 'Your password'),
          onChanged: (_) => setState(() {}),
        ),
        if (_needsOldCode)
          TextField(
            controller: _oldCode,
            keyboardType: TextInputType.number,
            maxLength: 6,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            decoration: const InputDecoration(labelText: 'Code from your current authenticator'),
            onChanged: (_) => setState(() {}),
          ),
        const SizedBox(height: 16),
        FilledButton(
          onPressed: _busy || _password.text.isEmpty || (_needsOldCode && _oldCode.text.length != 6)
              ? null
              : _start,
          child: const Text('Continue'),
        ),
      ];

  List<Widget> _linkStep() => [
        if (widget.onLink != null) ...[
          Text('Admins log in with a code from Google Authenticator. Link it once now; '
              'after this, every login asks for its 6-digit code.',
              style: Theme.of(context).textTheme.bodyLarge),
          const SizedBox(height: 4),
          Text('Install Google Authenticator from the Play Store first if you don\'t have it.',
              style: Theme.of(context).textTheme.bodySmall),
          const SizedBox(height: 16),
        ],
        Text('1. Add this account to Google Authenticator',
            style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        FilledButton.icon(
          icon: const Icon(Icons.open_in_new),
          label: const Text('Open in Google Authenticator'),
          onPressed: _openInApp,
        ),
        const SizedBox(height: 8),
        const Text('Or scan this code with the authenticator on another phone:'),
        const SizedBox(height: 8),
        Center(
          child: Container(
            color: Colors.white, // QR codes need a light background, also in dark mode
            padding: const EdgeInsets.all(8),
            child: QrImageView(data: _uri!, size: 200),
          ),
        ),
        const SizedBox(height: 8),
        const Text('Or choose "Enter a setup key" in the app and type:'),
        Row(children: [
          Expanded(
            child: SelectableText(_groupedSecret,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 16)),
          ),
          IconButton(
            tooltip: 'Copy',
            icon: const Icon(Icons.copy),
            onPressed: () {
              Clipboard.setData(ClipboardData(text: _secret!));
              ScaffoldMessenger.of(context)
                  .showSnackBar(const SnackBar(content: Text('Setup key copied')));
            },
          ),
        ]),
        const Divider(height: 32),
        Text('2. Enter the 6-digit code it shows', style: Theme.of(context).textTheme.titleMedium),
        TextField(
          controller: _code,
          keyboardType: TextInputType.number,
          textAlign: TextAlign.center,
          maxLength: 6,
          style: const TextStyle(fontSize: 28, letterSpacing: 8),
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
          onChanged: (_) => setState(() {}),
        ),
        FilledButton(
          onPressed: _busy || _code.text.length != 6 ? null : _confirm,
          child: const Text('Link'),
        ),
      ];
}
