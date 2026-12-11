import 'dart:io';

import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

import '../api/api_client.dart';
import '../auth/session.dart';
import '../auth/two_factor.dart';
import 'import_attendance_screen.dart';

/// The admin's ⋮ menu, the same on every tab: attendance CSV download / import,
/// Google Authenticator, log out.
class AdminMenu extends StatefulWidget {
  const AdminMenu({super.key, required this.session, this.onImported});
  final Session session;

  /// Called after an attendance import was saved (e.g. to reload the list shown).
  final VoidCallback? onImported;

  @override
  State<AdminMenu> createState() => _AdminMenuState();
}

class _AdminMenuState extends State<AdminMenu> {
  bool _exporting = false;

  ApiClient get _api => widget.session.api;

  void _snack(String msg) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _exportCsv() async {
    final today = DateTime.now();
    final d = await showDatePicker(
      context: context,
      initialDate: today,
      firstDate: DateTime(2024),
      lastDate: today,
      initialDatePickerMode: DatePickerMode.year,
      helpText: 'Month to download: pick any day in it',
    );
    if (d == null) return;
    setState(() => _exporting = true);
    try {
      final (name, bytes) = await _api.attendanceCsv(d.year, d.month);
      final file = File('${(await getTemporaryDirectory()).path}/$name');
      await file.writeAsBytes(bytes);
      await SharePlus.instance.share(ShareParams(
        files: [XFile(file.path, mimeType: 'text/csv')],
        subject: name,
      ));
    } on ApiException catch (e) {
      _snack(e.message);
    } catch (e) {
      _snack('Export failed: $e');
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  Future<void> _importCsv() async {
    final done = await Navigator.of(context).push<bool>(
        MaterialPageRoute(builder: (_) => ImportAttendanceScreen(api: _api)));
    if (done == true) widget.onImported?.call();
  }

  /// Link (or move) Google Authenticator, needed for login, salary and admin changes.
  Future<void> _twoFactor() async {
    final linked = widget.session.user?.totpEnabled == true;
    if (linked) {
      final move = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          icon: const Icon(Icons.verified_user, color: Colors.green),
          title: const Text('Google Authenticator is linked'),
          content: const Text('Login, salary and admin changes ask for its code. '
              'Got a new phone? Move it there.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Close')),
            TextButton(
                onPressed: () => Navigator.pop(c, true), child: const Text('Move to new phone')),
          ],
        ),
      );
      if (move != true || !mounted) return;
    }
    final linkCode = await Navigator.of(context).push<String>(MaterialPageRoute(
        builder: (_) => TwoFactorSetupScreen(api: _api, alreadyLinked: linked)));
    if (linkCode != null) {
      await widget.session.refresh();
      if (mounted) setState(() {});
    }
  }

  @override
  Widget build(BuildContext context) {
    return Row(mainAxisSize: MainAxisSize.min, children: [
      if (_exporting)
        const Padding(
          padding: EdgeInsets.all(12),
          child: SizedBox.square(dimension: 20, child: CircularProgressIndicator(strokeWidth: 2)),
        ),
      // One labelled menu instead of several icons to guess.
      PopupMenuButton<String>(
        tooltip: 'Menu',
        onSelected: (v) => switch (v) {
          'csv' => _exportCsv(),
          'import' => _importCsv(),
          '2fa' => _twoFactor(),
          _ => widget.session.logout(),
        },
        itemBuilder: (_) {
          final linked = widget.session.user?.totpEnabled == true;
          return [
            PopupMenuItem(
              value: 'csv',
              enabled: !_exporting,
              child: const ListTile(
                  leading: Icon(Icons.download),
                  title: Text('Download attendance (CSV)'),
                  subtitle: Text('One month, sheet layout')),
            ),
            const PopupMenuItem(
              value: 'import',
              child:
                  ListTile(leading: Icon(Icons.upload_file), title: Text('Import attendance (CSV)')),
            ),
            PopupMenuItem(
              value: '2fa',
              child: ListTile(
                leading: Icon(linked ? Icons.verified_user : Icons.gpp_maybe,
                    color: linked ? Colors.green : Colors.orange),
                title: const Text('Google Authenticator'),
                subtitle: Text(linked ? 'Linked' : 'Not linked yet'),
              ),
            ),
            const PopupMenuDivider(),
            const PopupMenuItem(
                value: 'logout',
                child: ListTile(leading: Icon(Icons.logout), title: Text('Log out'))),
          ];
        },
      ),
    ]);
  }
}
