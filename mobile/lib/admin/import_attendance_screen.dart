import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../auth/two_factor.dart';

/// Picks a CSV file: (file name, bytes), or null if cancelled.
typedef CsvPicker = Future<(String, Uint8List)?> Function();

Future<(String, Uint8List)?> _pickCsv() async {
  final f = await FilePicker.pickFile(type: FileType.custom, allowedExtensions: ['csv']);
  if (f == null) return null;
  return (f.name, await f.xFile.readAsBytes());
}

/// Admin → menu → Import attendance (CSV): one month of the attendance register.
///
/// The file is checked first (a preview, nothing saved); Import then saves it.
class ImportAttendanceScreen extends StatefulWidget {
  const ImportAttendanceScreen({super.key, required this.api, this.pickCsv = _pickCsv});
  final ApiClient api;
  final CsvPicker pickCsv;

  @override
  State<ImportAttendanceScreen> createState() => _ImportAttendanceScreenState();
}

class _ImportAttendanceScreenState extends State<ImportAttendanceScreen> {
  // The sheet has no month in it: default to last month, the usual one to import.
  DateTime _month = DateTime(DateTime.now().year, DateTime.now().month - 1);
  String? _fileName;
  Uint8List? _bytes;
  bool _createMissing = false;

  /// Times typed in the app for flagged days: (row index, day) -> (in, out).
  /// Sent with the file; the file itself is not changed.
  final _fixes = <(int, int), (String, String)>{};

  List<Map<String, Object>> get _fixList => [
        for (final MapEntry(key: (row, day), value: (tin, tout)) in _fixes.entries)
          {'row': row, 'day': day, 'in': tin, 'out': tout},
      ];
  bool _busy = false;
  String? _error;
  ImportResult? _preview;

  DateTime get _thisMonth => DateTime(DateTime.now().year, DateTime.now().month);

  Future<void> _choose() async {
    final picked = await widget.pickCsv();
    if (picked == null) return;
    setState(() {
      _fileName = picked.$1;
      _bytes = picked.$2;
      _fixes.clear(); // fixes belong to the old file's rows
    });
    await _check();
  }

  void _setMonth(DateTime m) {
    final month = DateTime(m.year, m.month);
    if (month.isAfter(_thisMonth)) return;
    setState(() {
      _month = month;
    });
    _check();
  }

  /// Preview: what would be imported. Nothing is saved.
  Future<void> _check() async {
    if (_bytes == null) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final r = await widget.api.importAttendance(_month.year, _month.month, _bytes!, _fileName!,
          createMissing: _createMissing, fixes: _fixList);
      if (mounted) setState(() => _preview = r);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _preview = null;
          _error = e.message;
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _import() async {
    final p = _preview!;
    final month = DateFormat.yMMMM().format(_month);
    final people = p.rows.where((r) => r.imported).length;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Import $month?'),
        content: Text('${p.days} days for $people employee${people == 1 ? '' : 's'}.\n\n'
            'Attendance imported earlier for these employees in $month is replaced. '
            'Check-ins made in the app are kept.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Import')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => _busy = true);
    try {
      final r = await withTwoFactor(
        context,
        widget.api,
        (code) => widget.api.importAttendance(_month.year, _month.month, _bytes!, _fileName!,
            apply: true, createMissing: _createMissing, fixes: _fixList, totp: code),
        purpose: 'Confirm attendance import',
      );
      if (r == null || !mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Imported ${r.days} days of attendance for $month')));
      Navigator.pop(context, true);
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = _preview;
    return Scaffold(
      appBar: AppBar(title: const Text('Import attendance')),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
        children: [
          Text(
            'Use the attendance sheet layout: a NAMES column, then "1 in", "1 out", '
            '"1 diff", "1 shift", "1 overtime" for each day. Download attendance (CSV) '
            'gives a file in this layout.',
            style: TextStyle(color: Theme.of(context).colorScheme.onSurfaceVariant),
          ),
          const SizedBox(height: 16),
          _label('Month of the sheet'),
          _monthBar(),
          const SizedBox(height: 12),
          _label('File'),
          OutlinedButton.icon(
            icon: const Icon(Icons.upload_file),
            label: Text(_fileName ?? 'Choose CSV file', overflow: TextOverflow.ellipsis),
            onPressed: _busy ? null : _choose,
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Add missing names as new employees'),
            subtitle: const Text('Without a phone. Otherwise names not found are skipped.'),
            value: _createMissing,
            onChanged: _busy
                ? null
                : (v) {
                    setState(() => _createMissing = v);
                    _check();
                  },
          ),
          if (_busy) const LinearProgressIndicator(),
          if (_error != null) _errorCard(_error!),
          if (p != null && !_busy) ..._previewCards(p),
        ],
      ),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
          child: FilledButton.icon(
            icon: const Icon(Icons.download_done),
            label: Text(p == null ? 'Import' : 'Import ${p.days} days'),
            onPressed: p != null && p.days > 0 && !_busy ? _import : null,
          ),
        ),
      ),
    );
  }

  Future<void> _fix(ImportRow row, ImportIssue issue) async {
    final v = await showDialog<(String, String)>(
        context: context, builder: (_) => FixDayDialog(row: row, issue: issue, month: _month));
    if (v == null) return;
    setState(() => _fixes[(row.index, issue.day)] = v);
    await _check();
  }

  Future<void> _undoFixes(ImportRow row) async {
    setState(() => _fixes.removeWhere((k, _) => k.$1 == row.index));
    await _check();
  }

  Widget _label(String t) => Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Text(t, style: const TextStyle(fontWeight: FontWeight.w600)),
      );

  Widget _monthBar() => Row(children: [
        IconButton(
            tooltip: 'Previous month',
            icon: const Icon(Icons.chevron_left),
            onPressed: _busy ? null : () => _setMonth(DateTime(_month.year, _month.month - 1))),
        Expanded(
          child: Text(DateFormat.yMMMM().format(_month),
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
        ),
        IconButton(
            tooltip: 'Next month',
            icon: const Icon(Icons.chevron_right),
            onPressed: _busy || !_month.isBefore(_thisMonth)
                ? null
                : () => _setMonth(DateTime(_month.year, _month.month + 1))),
      ]);

  Widget _errorCard(String msg) => Card(
        color: Theme.of(context).colorScheme.errorContainer,
        child: ListTile(leading: const Icon(Icons.error_outline), title: Text(msg)),
      );

  List<Widget> _previewCards(ImportResult p) {
    final cs = Theme.of(context).colorScheme;
    final found = p.rows.where((r) => r.imported).length;
    final skipped = p.rows.length - found;
    return [
      const SizedBox(height: 8),
      Card(
        color: cs.primaryContainer,
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${p.days} days to import',
                style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            Text('$found employee${found == 1 ? '' : 's'}'
                '${skipped > 0 ? ' · $skipped row${skipped == 1 ? '' : 's'} skipped' : ''}'
                ' · nothing is saved until you tap Import'),
          ]),
        ),
      ),
      if (p.days == 0 && p.rows.any((r) => r.status == 'not_found'))
        Card(
          color: cs.tertiaryContainer,
          child: const ListTile(
            leading: Icon(Icons.person_search),
            title: Text('Names in the file don\'t match any employee'),
            subtitle: Text('Turn on "Add missing names as new employees" above, or add them '
                'in Employees first with the same names as in the sheet.'),
          ),
        ),
      for (final w in p.warnings)
        Card(child: ListTile(leading: const Icon(Icons.info_outline), title: Text(w))),
      const SizedBox(height: 4),
      for (final r in p.rows)
        _RowCard(row: r, onFix: (i) => _fix(r, i), onUndo: () => _undoFixes(r)),
    ];
  }
}

class _RowCard extends StatelessWidget {
  const _RowCard({required this.row, required this.onFix, required this.onUndo});
  final ImportRow row;
  final void Function(ImportIssue) onFix;
  final VoidCallback onUndo;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final (label, color) = switch (row.status) {
      'matched' => (row.empCode ?? 'Found', Colors.green),
      'new' => ('New employee', Colors.blue),
      'not_found' => ('Not found', Colors.red),
      'ambiguous' => ('Same name twice', Colors.red),
      _ => ('Repeated row', Colors.red),
    };
    final details = row.imported
        ? '${row.days} days · ${row.shifts} shifts · ${row.hours} h · OT ${row.overtime} h'
        : row.status == 'not_found'
            ? 'Skipped. Add this employee, fix the name, or turn on "Add missing names".'
            : 'Skipped';
    // Notes that can't be fixed here (app check-ins, future days, finalized salary)
    final issueText = {for (final i in row.issues) 'Day ${i.day}: ${i.message}'};
    final otherNotes = row.warnings.where((w) => !issueText.contains(w)).toList();
    final canFix = row.imported || row.status == 'not_found';
    final notes = row.issues.length + otherNotes.length;
    return Card(
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        ListTile(
          title: Text(row.name, overflow: TextOverflow.ellipsis),
          subtitle: Text(details),
          trailing: Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(
                color: color.withValues(alpha: 0.12), borderRadius: BorderRadius.circular(12)),
            child: Text(label,
                style: TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w600)),
          ),
        ),
        if (row.fixed.isNotEmpty)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 8, 4),
            child: Row(children: [
              const Icon(Icons.edit_note, size: 18, color: Colors.deepOrange),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                    'Fixed in the app: day${row.fixed.length == 1 ? '' : 's'} '
                    '${row.fixed.join(', ')}',
                    style: const TextStyle(fontSize: 13, color: Colors.deepOrange)),
              ),
              TextButton(onPressed: onUndo, child: const Text('Undo')),
            ]),
          ),
        if (notes > 0)
          ExpansionTile(
            dense: true,
            initiallyExpanded: row.issues.isNotEmpty && canFix,
            leading: const Icon(Icons.warning_amber, color: Colors.orange, size: 20),
            title: Text('$notes note${notes == 1 ? '' : 's'}',
                style: TextStyle(fontSize: 13, color: cs.onSurfaceVariant)),
            childrenPadding: const EdgeInsets.fromLTRB(16, 0, 8, 8),
            expandedCrossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final i in row.issues)
                Row(children: [
                  Expanded(
                    child: Text('• Day ${i.day}: ${i.message}',
                        style: const TextStyle(fontSize: 13)),
                  ),
                  if (canFix)
                    TextButton.icon(
                      icon: const Icon(Icons.edit, size: 16),
                      label: const Text('Fix'),
                      onPressed: () => onFix(i),
                    ),
                ]),
              for (final w in otherNotes)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Text('• $w', style: const TextStyle(fontSize: 13)),
                ),
            ],
          ),
      ]),
    );
  }
}

/// Parses a time as written in the sheet ("7:00 pm", "19:00"); null if unreadable.
TimeOfDay? sheetTime(String raw) {
  final m = RegExp(r'^(\d{1,2})\s*[:.]\s*(\d{2})(?::\d{2})?\s*([ap])?\.?\s*m?\.?$',
          caseSensitive: false)
      .firstMatch(raw.trim());
  if (m == null) return null;
  var h = int.parse(m.group(1)!);
  final min = int.parse(m.group(2)!);
  final ap = m.group(3)?.toLowerCase();
  if (min > 59 || h > 23) return null;
  if (ap != null) {
    if (h < 1 || h > 12) return null;
    h = h % 12 + (ap == 'p' ? 12 : 0);
  }
  return TimeOfDay(hour: h, minute: min);
}

/// "7:05 pm": always with am/pm, so the server never has to guess.
String sheetFormat(TimeOfDay t) =>
    '${t.hourOfPeriod == 0 ? 12 : t.hourOfPeriod}:${t.minute.toString().padLeft(2, '0')} '
    '${t.period == DayPeriod.am ? 'am' : 'pm'}';

/// Type the right clock-in / clock-out for one flagged day. Pops (in, out), or
/// ('', '') to mark the day absent.
class FixDayDialog extends StatefulWidget {
  const FixDayDialog({super.key, required this.row, required this.issue, required this.month});
  final ImportRow row;
  final ImportIssue issue;
  final DateTime month;

  @override
  State<FixDayDialog> createState() => _FixDayDialogState();
}

class _FixDayDialogState extends State<FixDayDialog> {
  late TimeOfDay? _in = sheetTime(widget.issue.inTime);
  late TimeOfDay? _out = sheetTime(widget.issue.outTime);

  int? get _minutes {
    if (_in == null || _out == null) return null;
    final d = (_out!.hour * 60 + _out!.minute) - (_in!.hour * 60 + _in!.minute);
    return d <= 0 ? d + 1440 : d; // out before in: next morning
  }

  Future<void> _pick(bool isIn) async {
    final t = await showTimePicker(
      context: context,
      initialTime: (isIn ? _in : _out) ?? TimeOfDay(hour: isIn ? 9 : 18, minute: 0),
      helpText: isIn ? 'Clock-in' : 'Clock-out',
    );
    if (t != null) setState(() => isIn ? _in = t : _out = t);
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final i = widget.issue;
    final day = DateTime(widget.month.year, widget.month.month, i.day);
    final m = _minutes;
    String cell(String v) => v.isEmpty ? '—' : v;
    return AlertDialog(
      title: Text('${widget.row.name}, ${DateFormat('d MMM (EEE)').format(day)}',
          style: const TextStyle(fontSize: 18)),
      content: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start,
            children: [
          Text(i.message, style: const TextStyle(color: Colors.deepOrange)),
          const SizedBox(height: 6),
          Text('In the file: in ${cell(i.inTime)} · out ${cell(i.outTime)} · '
              'diff ${cell(i.diff)}',
              style: TextStyle(fontSize: 13, color: cs.onSurfaceVariant)),
          const SizedBox(height: 16),
          _timeRow('Clock-in', _in, () => _pick(true)),
          const SizedBox(height: 8),
          _timeRow('Clock-out', _out, () => _pick(false)),
          const SizedBox(height: 12),
          if (m != null)
            Text(
                '${(m / 60).toStringAsFixed(2)} hours'
                '${_out!.hour * 60 + _out!.minute <= _in!.hour * 60 + _in!.minute ? ' (out the next morning)' : ''}',
                style: const TextStyle(fontWeight: FontWeight.w600)),
          if (_out == null && _in != null)
            Text('No clock-out: the day is kept but its hours are not counted.',
                style: TextStyle(fontSize: 13, color: cs.onSurfaceVariant)),
        ]),
      ),
      actions: [
        TextButton(
            onPressed: () => Navigator.pop(context, ('', '')), child: const Text('Absent')),
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
          onPressed: _in == null
              ? null
              : () => Navigator.pop(
                  context, (sheetFormat(_in!), _out == null ? '' : sheetFormat(_out!))),
          child: const Text('Use these times'),
        ),
      ],
    );
  }

  Widget _timeRow(String label, TimeOfDay? t, VoidCallback onTap) => Row(children: [
        Expanded(child: Text(label)),
        OutlinedButton.icon(
          icon: const Icon(Icons.schedule, size: 18),
          label: Text(t == null ? 'Pick' : sheetFormat(t)),
          onPressed: onTap,
        ),
      ]);
}
