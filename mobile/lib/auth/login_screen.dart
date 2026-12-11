import 'package:flutter/material.dart';

import '../api/api_client.dart';
import 'session.dart';
import 'two_factor.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, required this.session});
  final Session session;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _mobile = TextEditingController();
  final _password = TextEditingController();
  bool _busy = false;
  bool _hide = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _error = widget.session.logoutMessage;
  }

  Future<void> _submit() async {
    if (_mobile.text.trim().isEmpty || _password.text.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final mobile = _mobile.text, password = _password.text;
    String? code;
    String? codeError;
    try {
      // Admins: the server asks for a Google Authenticator code (or, at the first
      // login, for linking it). Employees log in at the first try.
      while (true) {
        try {
          await widget.session.login(mobile, password, totpCode: code);
          return;
        } on ApiException catch (e) {
          if (!mounted) return;
          switch (e.twoFactor) {
            case 'setup_required':
              await _linkAuthenticator(mobile, password);
              return;
            case 'code_required':
            case 'invalid':
              codeError = e.twoFactor == 'invalid' ? e.message : null;
              code = await askTotpCode(context, title: 'Admin login', error: codeError);
              if (code == null) return; // cancelled
            default:
              rethrow; // wrong password, locked, offline...
          }
        }
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// First admin login: link Google Authenticator; its first code logs in.
  Future<void> _linkAuthenticator(String mobile, String password) async {
    final (secret, uri) = await widget.session.loginTotpSetup(mobile, password);
    if (!mounted) return;
    await Navigator.of(context).push<String>(MaterialPageRoute(
      builder: (_) => TwoFactorSetupScreen(
        api: widget.session.api,
        secret: secret,
        uri: uri,
        onLink: (c) => widget.session.login(mobile, password, totpCode: c),
      ),
    ));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 400),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Center(child: Image.asset('assets/logo.png', width: 104, height: 104)),
                const SizedBox(height: 16),
                Text('SAT Clock-in',
                    textAlign: TextAlign.center,
                    style: Theme.of(context)
                        .textTheme
                        .headlineSmall
                        ?.copyWith(fontWeight: FontWeight.w700)),
                const SizedBox(height: 32),
                TextField(
                  controller: _mobile,
                  decoration: const InputDecoration(
                      labelText: 'Mobile number', prefixIcon: Icon(Icons.phone)),
                  keyboardType: TextInputType.phone,
                  autofillHints: const [AutofillHints.telephoneNumber],
                  textInputAction: TextInputAction.next,
                ),
                const SizedBox(height: 16),
                TextField(
                  controller: _password,
                  obscureText: _hide,
                  decoration: InputDecoration(
                    labelText: 'Password',
                    prefixIcon: const Icon(Icons.lock),
                    suffixIcon: IconButton(
                        icon: Icon(_hide ? Icons.visibility : Icons.visibility_off),
                        onPressed: () => setState(() => _hide = !_hide)),
                  ),
                  onSubmitted: (_) => _submit(),
                ),
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 16),
                    child: Text(_error!,
                        style: TextStyle(color: Theme.of(context).colorScheme.error)),
                  ),
                const SizedBox(height: 24),
                FilledButton(
                  style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(56)),
                  onPressed: _busy ? null : _submit,
                  child: _busy
                      ? const SizedBox.square(
                          dimension: 24, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.arrow_forward, size: 32),
                ),
              ]),
            ),
          ),
        ),
      ),
    );
  }
}
