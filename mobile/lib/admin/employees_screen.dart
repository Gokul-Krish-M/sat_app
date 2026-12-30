import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../auth/session.dart';
import '../auth/two_factor.dart';
import '../clock/face_capture_screen.dart';
import '../widgets/auth_image.dart';
import '../widgets/search_field.dart';
import 'admin_menu.dart';
import 'employee_day_screen.dart';

const _enrollPhotoCount = 3;

class EmployeesScreen extends StatefulWidget {
  const EmployeesScreen({super.key, required this.session});
  final Session session;

  @override
  State<EmployeesScreen> createState() => _EmployeesScreenState();
}

class _EmployeesScreenState extends State<EmployeesScreen> {
  late Future<List<AppUser>> _list;
  bool _showInactive = false;
  String _query = '';

  ApiClient get _api => widget.session.api;

  @override
  void initState() {
    super.initState();
    _list = _api.employees(); // no setState inside initState
  }

  void _load() => setState(() {
        _list = _api.employees();
      });

  void _snack(String msg) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));

  Future<void> _addOrEdit([AppUser? existing]) async {
    final saved = await showDialog<AppUser>(
      context: context,
      builder: (_) => _EmployeeDialog(api: _api, existing: existing),
    );
    if (saved == null) return;
    _load();
    if (existing == null && saved.role == 'employee' && mounted) {
      final enrollNow = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: Text('Enroll ${saved.name}\'s face now?'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Later')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Enroll')),
          ],
        ),
      );
      if (enrollNow == true) await _enroll(saved);
    }
  }

  Future<void> _enroll(AppUser u) async {
    final consent = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Consent'),
        content: Text(
            'Confirm that ${u.name} has agreed (in writing) to the use of their face photos '
            'for attendance. Photos are deleted when they leave.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Confirmed')),
        ],
      ),
    );
    if (consent != true || !mounted) return;

    final result = await Navigator.of(context).push<CaptureResult>(MaterialPageRoute(
      builder: (_) => FaceCaptureScreen(enrollCount: _enrollPhotoCount, personName: u.name),
    ));
    if (result == null || !mounted) return;
    showDialog(
        context: context,
        barrierDismissible: false,
        builder: (_) => const Center(child: CircularProgressIndicator()));
    try {
      await _api.enroll(u.id, result.photos);
      if (mounted) _snack('${u.name} enrolled');
    } on ApiException catch (e) {
      if (mounted) _snack('Enrollment failed: ${e.message}. Please retake.');
    } finally {
      if (mounted) Navigator.of(context).pop();
      _load();
    }
  }

  Future<void> _remove(AppUser u) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Remove ${u.name}?'),
        content: const Text(
            'They can no longer clock in. Their face data and photos are deleted. '
            'Past attendance records are kept.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(
              style: FilledButton.styleFrom(backgroundColor: Colors.red),
              onPressed: () => Navigator.pop(c, true),
              child: const Text('Remove')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      final done = await withTwoFactor(context, _api,
          (code) => _api.removeEmployee(u.id, totp: code).then((_) => true),
          purpose: 'Remove admin ${u.name}');
      if (done == true) _load();
    } on ApiException catch (e) {
      _snack(e.message);
    }
  }

  Future<void> _restore(AppUser u) async {
    final restored = await showDialog<AppUser>(
      context: context,
      builder: (_) => _RestoreDialog(api: _api, user: u),
    );
    if (restored == null || !mounted) return;
    setState(() => _showInactive = false); // back to the normal list, where they now are
    _load();
    _snack('${restored.name} is an employee again (${restored.empCode})');
    if (restored.isAdmin) return; // admins are not enrolled
    // Their face data was deleted at removal: without it they can't clock in.
    final enrollNow = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Enroll ${restored.name}\'s face now?'),
        content: const Text('Their face data was deleted when they were removed. '
            'They can clock in again once their face is enrolled.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Later')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Enroll')),
        ],
      ),
    );
    if (enrollNow == true && mounted) await _enroll(restored);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Employees'),
        bottom: SearchBarBottom(
          hint: 'Search name, EMP number or mobile',
          onChanged: (q) => setState(() => _query = q),
        ),
        actions: [AdminMenu(session: widget.session)],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _addOrEdit(),
        icon: const Icon(Icons.person_add),
        label: const Text('Add employee'),
      ),
      body: FutureBuilder(
        future: _list,
        builder: (context, snap) {
          if (snap.hasError) return Center(child: Text('${snap.error}'));
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final removed = snap.data!.where((u) => !u.active).length;
          // The chip switches between current staff and only the removed ones.
          final users = snap.data!
              .where((u) => _showInactive ? !u.active : u.active)
              .where((u) => matchesQuery(_query, [u.name, u.empCode, u.mobile]))
              .toList();
          return RefreshIndicator(
            onRefresh: () async {
              _load();
              await _list;
            },
            child: ListView(
              padding: const EdgeInsets.only(bottom: 88),
              children: [
                if (removed > 0 || _showInactive)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: FilterChip(
                        label: Text('Show removed employees ($removed)'),
                        selected: _showInactive,
                        onSelected: (v) => setState(() => _showInactive = v),
                      ),
                    ),
                  ),
                if (_showInactive && users.isNotEmpty)
                  const Padding(
                    padding: EdgeInsets.fromLTRB(16, 8, 16, 0),
                    child: Text('Tap ⋮ → "Add back as employee" to re-hire someone.'),
                  ),
                for (final u in users) _tile(u),
                if (_showInactive && users.isEmpty && _query.isEmpty)
                  const Padding(
                    padding: EdgeInsets.all(32),
                    child: Text('No removed employees', textAlign: TextAlign.center),
                  ),
                if (users.isEmpty && _query.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.all(32),
                    child: Text('No employee matches "$_query"', textAlign: TextAlign.center),
                  ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget _tile(AppUser u) {
    final tags = <String>[
      u.empCode,
      if (u.mobile != null) u.mobile!,
      if (u.isAdmin) 'Admin',
      if (!u.hasPhone) 'No phone (login blocked)',
      if (!u.isAdmin && u.active) u.enrolled ? 'Face enrolled' : 'Face not enrolled',
      if (!u.active) 'Removed',
    ];
    final muted = Theme.of(context).disabledColor;
    return ListTile(
      leading: Avatar(_api, u.enrolled ? u.photoPath : null),
      title: Text(u.name, style: u.active ? null : TextStyle(color: muted)),
      subtitle: Text(tags.join(' · ')),
      // Every action is a labelled menu item: no icons to guess.
      trailing: PopupMenuButton<String>(
        tooltip: 'Actions',
        onSelected: (v) => switch (v) {
          'history' => openEmployeeHistory(context, _api, u.id, u.name),
          'face' => _enroll(u),
          'edit' => _addOrEdit(u),
          'restore' => _restore(u),
          _ => _remove(u),
        },
        itemBuilder: (_) => [
          // History stays available after removal (payroll records are kept).
          if (!u.isAdmin) _item('history', Icons.history, 'Attendance history'),
          if (u.active && !u.isAdmin)
            _item('face', Icons.face, u.enrolled ? 'Re-enroll face' : 'Enroll face'),
          if (u.active) _item('edit', Icons.edit, 'Edit details'),
          if (u.active) _item('remove', Icons.person_remove, 'Remove (left company)'),
          if (!u.active) _item('restore', Icons.person_add_alt_1, 'Add back as employee'),
        ],
      ),
    );
  }

  PopupMenuItem<String> _item(String value, IconData icon, String label) => PopupMenuItem(
        value: value,
        child: Row(children: [Icon(icon, size: 20), const SizedBox(width: 12), Text(label)]),
      );

}

/// Re-hire a removed employee: same employee number, attendance history and salary
/// rates. The mobile number can be changed (e.g. they have a new SIM) and the old
/// password kept or replaced.
class _RestoreDialog extends StatefulWidget {
  const _RestoreDialog({required this.api, required this.user});
  final ApiClient api;
  final AppUser user;

  @override
  State<_RestoreDialog> createState() => _RestoreDialogState();
}

class _RestoreDialogState extends State<_RestoreDialog> {
  final _form = GlobalKey<FormState>();
  late final _mobile = TextEditingController(text: widget.user.mobile);
  final _password = TextEditingController();
  bool _hidePassword = true;
  bool _busy = false;
  String? _error;

  AppUser get _u => widget.user;
  bool get _hasPhone => _u.hasPhone || _u.isAdmin;
  bool get _needsPassword => _hasPhone && !_u.hasPassword;

  Future<void> _save() async {
    if (!_form.currentState!.validate()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final mobile = _mobile.text.trim();
    final changedMobile = mobile.isNotEmpty && mobile != (_u.mobile ?? '');
    try {
      // Bringing back an admin asks for a Google Authenticator code (server decides).
      final restored = await withTwoFactor(
        context,
        widget.api,
        (code) => widget.api.restoreEmployee(_u.id,
            mobile: changedMobile ? mobile : null,
            password: _password.text.isEmpty ? null : _password.text,
            totp: code),
        purpose: 'Restore admin ${_u.name}',
      );
      if (restored != null && mounted) Navigator.of(context).pop(restored);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Add ${_u.name} back?'),
      content: Form(
        key: _form,
        child: SingleChildScrollView(
          child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('${_u.empCode} becomes active again with their past attendance and '
                    'salary rates. Their face must be enrolled again, and the first phone '
                    'they log in on becomes their phone.'),
                TextFormField(
                  controller: _mobile,
                  keyboardType: TextInputType.phone,
                  decoration: InputDecoration(
                    labelText: _hasPhone ? 'Mobile number (login)' : 'Mobile number (optional)',
                  ),
                  validator: (v) {
                    final digits = (v ?? '').replaceAll(RegExp(r'\D'), '');
                    if (digits.isEmpty) return _hasPhone ? 'Required' : null;
                    if (digits.length < 10) return 'Enter a 10-digit number';
                    return null;
                  },
                ),
                if (_hasPhone)
                  TextFormField(
                    controller: _password,
                    obscureText: _hidePassword,
                    decoration: InputDecoration(
                        labelText: _needsPassword ? 'Password' : 'New password (optional)',
                        suffixIcon: IconButton(
                            tooltip: _hidePassword ? 'Show password' : 'Hide password',
                            icon: Icon(_hidePassword ? Icons.visibility : Icons.visibility_off),
                            onPressed: () => setState(() => _hidePassword = !_hidePassword)),
                        helperText:
                            _needsPassword ? null : 'Leave empty to keep the old password'),
                    validator: (v) {
                      final s = v ?? '';
                      if (_needsPassword && s.length < 8) return 'At least 8 characters';
                      if (s.isNotEmpty && s.length < 8) return 'At least 8 characters';
                      return null;
                    },
                  ),
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Text(_error!,
                        style: TextStyle(color: Theme.of(context).colorScheme.error)),
                  ),
              ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: _busy ? null : _save, child: const Text('Add back')),
      ],
    );
  }
}

class _EmployeeDialog extends StatefulWidget {
  const _EmployeeDialog({required this.api, this.existing});
  final ApiClient api;
  final AppUser? existing;

  @override
  State<_EmployeeDialog> createState() => _EmployeeDialogState();
}

class _EmployeeDialogState extends State<_EmployeeDialog> {
  final _form = GlobalKey<FormState>();
  late final _mobile = TextEditingController(text: widget.existing?.mobile);
  late final _name = TextEditingController(text: widget.existing?.name);
  final _password = TextEditingController();
  bool _hidePassword = true;
  late bool _hasPhone = widget.existing?.hasPhone ?? true;
  late bool _isAdmin = widget.existing?.isAdmin ?? false;
  bool _busy = false;
  String? _error;

  bool get _editing => widget.existing != null;

  Future<void> _save() async {
    if (!_form.currentState!.validate()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final pw = _password.text.isEmpty ? null : _password.text;
    final mobile = _mobile.text.trim().isEmpty ? null : _mobile.text.trim();
    try {
      // Creating or changing an admin asks for a Google Authenticator code (the
      // server decides; plain employees go straight through).
      final AppUser? saved = await withTwoFactor(
        context,
        widget.api,
        (code) => _editing
            ? widget.api.updateEmployee(widget.existing!.id,
                name: _name.text.trim(),
                mobile: mobile,
                hasPhone: _hasPhone,
                password: pw,
                totp: code)
            : widget.api.createEmployee(
                name: _name.text.trim(),
                mobile: mobile,
                hasPhone: _hasPhone,
                password: _hasPhone ? pw : null,
                role: _isAdmin ? 'admin' : 'employee',
                totp: code,
              ),
        purpose: _editing ? 'Change admin ${widget.existing!.name}' : 'Create admin',
      );
      if (saved != null && mounted) Navigator.of(context).pop(saved);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    // A password is kept when "Has own phone" is switched off, so switching it back
    // on only needs a new password if none was ever set.
    final needsPassword = _hasPhone && !(widget.existing?.hasPassword ?? false);
    return AlertDialog(
      title: Text(_editing ? 'Edit employee' : 'New employee'),
      content: Form(
        key: _form,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            ListTile(
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.badge),
              title: Text(_editing ? widget.existing!.empCode : 'Auto-assigned'),
              subtitle: const Text('Employee number'),
            ),
            TextFormField(
              controller: _name,
              decoration: const InputDecoration(labelText: 'Name'),
              textCapitalization: TextCapitalization.words,
              validator: (v) => v == null || v.trim().isEmpty ? 'Required' : null,
            ),
            TextFormField(
              controller: _mobile,
              keyboardType: TextInputType.phone,
              decoration: InputDecoration(
                labelText: _hasPhone ? 'Mobile number (login)' : 'Mobile number (optional)',
              ),
              validator: (v) {
                final digits = (v ?? '').replaceAll(RegExp(r'\D'), '');
                if (digits.isEmpty) return _hasPhone ? 'Required' : null;
                if (digits.length < 10) return 'Enter a 10-digit number';
                return null;
              },
            ),
            if (!_isAdmin)
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Has own phone'),
                subtitle: Text(_hasPhone
                    ? 'Logs in and clocks in on their own phone'
                    : 'Login blocked; clocks in on a shared phone'),
                value: _hasPhone,
                onChanged: (v) => setState(() => _hasPhone = v),
              ),
            if (!_editing)
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Admin'),
                value: _isAdmin,
                onChanged: (v) => setState(() {
                  _isAdmin = v;
                  if (v) _hasPhone = true;
                }),
              ),
            if (_hasPhone)
              TextFormField(
                controller: _password,
                obscureText: _hidePassword,
                decoration: InputDecoration(
                    labelText: needsPassword ? 'Password' : 'New password (optional)',
                    suffixIcon: IconButton(
                        tooltip: _hidePassword ? 'Show password' : 'Hide password',
                        icon: Icon(_hidePassword ? Icons.visibility : Icons.visibility_off),
                        onPressed: () => setState(() => _hidePassword = !_hidePassword))),
                validator: (v) {
                  final s = v ?? '';
                  if (needsPassword && s.length < 8) return 'At least 8 characters';
                  if (!needsPassword && s.isNotEmpty && s.length < 8) return 'At least 8 characters';
                  return null;
                },
              ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ),
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: _busy ? null : _save, child: const Text('Save')),
      ],
    );
  }
}
