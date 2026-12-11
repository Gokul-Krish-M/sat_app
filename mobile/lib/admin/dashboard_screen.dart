import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../auth/session.dart';
import '../widgets/auth_image.dart';
import '../widgets/day_stats.dart';
import '../widgets/search_field.dart';
import 'admin_menu.dart';
import 'employee_day_screen.dart';

/// Who came today / yesterday / any date, plus CSV download and import.
class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key, required this.session});
  final Session session;

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

DateTime _dateOnly(DateTime d) => DateTime(d.year, d.month, d.day);

class _DashboardScreenState extends State<DashboardScreen> {
  DateTime _day = _dateOnly(DateTime.now());
  Future<DaySummary>? _summary;
  String _query = '';

  ApiClient get _api => widget.session.api;

  @override
  void initState() {
    super.initState();
    _summary = _api.daySummary(_day); // no setState inside initState
  }

  void _load() => setState(() {
        _summary = _api.daySummary(_day);
      });

  void _setDay(DateTime d) {
    _day = _dateOnly(d);
    _load();
  }

  DateTime get _today => _dateOnly(DateTime.now());
  DateTime get _yesterday => _today.subtract(const Duration(days: 1));

  Future<void> _pickDay() async {
    final d = await showDatePicker(
        context: context, initialDate: _day, firstDate: DateTime(2024), lastDate: _today);
    if (d != null) _setDay(d);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Attendance'),
        bottom: SearchBarBottom(
          hint: 'Search name, EMP number or "absent"',
          onChanged: (q) => setState(() => _query = q),
        ),
        actions: [AdminMenu(session: widget.session, onImported: _load)],
      ),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: Wrap(spacing: 8, children: [
            ChoiceChip(
                label: const Text('Today'),
                selected: _day == _today,
                onSelected: (_) => _setDay(_today)),
            ChoiceChip(
                label: const Text('Yesterday'),
                selected: _day == _yesterday,
                onSelected: (_) => _setDay(_yesterday)),
            ActionChip(
              avatar: const Icon(Icons.calendar_month, size: 18),
              label: Text(_day == _today || _day == _yesterday
                  ? 'Pick date'
                  : DateFormat.yMMMd().format(_day)),
              onPressed: _pickDay,
            ),
          ]),
        ),
        Expanded(
          child: FutureBuilder<DaySummary>(
            future: _summary,
            builder: (context, snap) {
              if (snap.hasError) {
                return Center(
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Text('${snap.error}'),
                    TextButton(onPressed: _load, child: const Text('Retry')),
                  ]),
                );
              }
              if (!snap.hasData) return const Center(child: CircularProgressIndicator());
              final s = snap.data!;
              // Also matches the status, so "absent" or "still in" lists just those people.
              final rows = s.rows
                  .where((r) => matchesQuery(
                      _query, [r.name, r.empCode, r.status, r.status.replaceAll('_', ' ')]))
                  .toList();
              return RefreshIndicator(
                onRefresh: () async {
                  _load();
                  await _summary;
                },
                child: ListView(children: [
                  _SummaryBar(summary: s),
                  for (final r in rows) _row(r),
                  if (rows.isEmpty && _query.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.all(32),
                      child: Text('No one matches "$_query"', textAlign: TextAlign.center),
                    ),
                ]),
              );
            },
          ),
        ),
      ]),
    );
  }

  Widget _row(DayRow r) {
    final subtitle = <String>[
      if (r.inTime != null)
        'IN ${fmtTime(r.inTime)}${r.inViaOtherPhone ? ' (via ${r.inDeviceOwner}\'s phone)' : ''}'
            '${r.outTime != null ? '  ·  OUT ${fmtTime(r.outTime)}${r.outViaOtherPhone ? ' (via ${r.outDeviceOwner}\'s phone)' : ''}' : ''}',
      if (r.hours != null)
        'Total ${fmtHours(r.hours)} · Regular ${fmtHours(r.regularHours)} · '
            'OT ${fmtHours(r.overtimeHours)}',
    ];
    return ListTile(
      leading: Avatar(_api, r.photoUrl, size: 44),
      title: Text('${r.name}  ·  ${r.empCode}'),
      subtitle: subtitle.isEmpty ? null : Text(subtitle.join('\n')),
      isThreeLine: subtitle.length > 1,
      trailing: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          StatusChip(r.status),
          if ((r.overtimeHours ?? 0) > 0)
            Text('+${fmtHours(r.overtimeHours)} OT',
                style: const TextStyle(color: Colors.deepOrange, fontSize: 12)),
        ],
      ),
      onTap: () => Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => EmployeeDayScreen(
            api: _api, userId: r.userId, name: r.name, day: _day, stats: r.stats),
      )),
      onLongPress: () => openEmployeeHistory(context, _api, r.userId, r.name),
    );
  }
}

class _SummaryBar extends StatelessWidget {
  const _SummaryBar({required this.summary});
  final DaySummary summary;

  @override
  Widget build(BuildContext context) {
    Widget tile(String label, int n, Color c) => Expanded(
          child: Card(
            color: c.withValues(alpha: 0.12),
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: Column(children: [
                Text('$n', style: TextStyle(fontSize: 28, fontWeight: FontWeight.bold, color: c)),
                Text(label),
              ]),
            ),
          ),
        );
    return Padding(
      padding: const EdgeInsets.all(8),
      child: Column(children: [
        Row(children: [
          tile('Present', summary.present, Colors.green),
          tile('Absent', summary.absent, Colors.red),
          tile('Still in', summary.stillIn, Colors.blue),
        ]),
        Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Text(
            'Hours worked ${fmtHours(summary.totalHours)} · Overtime ${fmtHours(summary.overtimeHours)}'
            '  —  tap a person for the day, long-press for monthly history',
            textAlign: TextAlign.center,
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ),
      ]),
    );
  }
}
