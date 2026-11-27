import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/models.dart';
import 'day_stats.dart';

typedef HistoryLoader = Future<AttendanceHistory> Function(DateTime from, DateTime to);
typedef OpenDay = void Function(BuildContext context, DateTime day, DayStats? stats);

/// Month-by-month attendance with totals. Used by the admin (any employee) and by
/// an employee (their own data only: the [load] function decides whose data it is).
class HistoryScreen extends StatefulWidget {
  const HistoryScreen({super.key, required this.title, required this.load, required this.openDay});
  final String title;
  final HistoryLoader load;
  final OpenDay openDay;

  @override
  State<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends State<HistoryScreen> {
  late DateTime _month = DateTime(DateTime.now().year, DateTime.now().month);
  Future<AttendanceHistory>? _data;

  DateTime get _today => DateTime(DateTime.now().year, DateTime.now().month, DateTime.now().day);
  bool get _isCurrentMonth => _month.year == _today.year && _month.month == _today.month;

  @override
  void initState() {
    super.initState();
    _data = _fetch();
  }

  Future<AttendanceHistory> _fetch() {
    final last = DateTime(_month.year, _month.month + 1, 0);
    return widget.load(_month, last.isAfter(_today) ? _today : last);
  }

  void _setMonth(DateTime m) => setState(() {
        _month = DateTime(m.year, m.month);
        _data = _fetch();
      });

  /// Calendar: pick any date to open that day's details.
  Future<void> _pickDate() async {
    final d = await showDatePicker(
      context: context,
      initialDate: _isCurrentMonth ? _today : DateTime(_month.year, _month.month + 1, 0),
      firstDate: DateTime(2024),
      lastDate: _today,
      helpText: 'Show attendance for',
    );
    if (d == null || !mounted) return;
    if (d.year != _month.year || d.month != _month.month) _setMonth(d);
    DayStats? stats;
    try {
      final h = await _data;
      stats = h?.days.where((x) => DateUtils.isSameDay(x.date, d)).firstOrNull;
    } catch (_) {
      // Month failed to load: the day screen fetches its own data.
    }
    if (!mounted) return;
    widget.openDay(context, d, stats);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title),
        actions: [
          IconButton(
              tooltip: 'Pick a date',
              icon: const Icon(Icons.calendar_month),
              onPressed: _pickDate),
        ],
      ),
      body: Column(children: [
        Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          IconButton(
              icon: const Icon(Icons.chevron_left),
              onPressed: () => _setMonth(DateTime(_month.year, _month.month - 1))),
          Text(DateFormat.yMMMM().format(_month),
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
          IconButton(
              icon: const Icon(Icons.chevron_right),
              onPressed: _isCurrentMonth
                  ? null
                  : () => _setMonth(DateTime(_month.year, _month.month + 1))),
        ]),
        Expanded(
          child: FutureBuilder<AttendanceHistory>(
            future: _data,
            builder: (context, snap) {
              if (snap.hasError) {
                return Center(
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Text('${snap.error}'),
                    TextButton(onPressed: () => _setMonth(_month), child: const Text('Retry')),
                  ]),
                );
              }
              if (!snap.hasData) return const Center(child: CircularProgressIndicator());
              final h = snap.data!;
              return RefreshIndicator(
                onRefresh: () async {
                  _setMonth(_month);
                  await _data;
                },
                child: ListView(children: [
                  _MonthTotals(h),
                  if (h.days.isEmpty)
                    const Padding(
                        padding: EdgeInsets.all(32),
                        child: Center(child: Text('No attendance in this month.'))),
                  for (final d in h.days)
                    HistoryDayTile(day: d, onTap: () => widget.openDay(context, d.date, d)),
                ]),
              );
            },
          ),
        ),
      ]),
    );
  }
}

class _MonthTotals extends StatelessWidget {
  const _MonthTotals(this.h);
  final AttendanceHistory h;

  @override
  Widget build(BuildContext context) {
    Widget cell(String label, String value, Color c) => Expanded(
          child: Column(children: [
            Text(value, style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: c)),
            Text(label, style: Theme.of(context).textTheme.bodySmall),
          ]),
        );
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 0, 12, 8),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 12),
        child: Column(children: [
          Row(children: [
            cell('Present', '${h.daysPresent}', Colors.green),
            cell('Absent', '${h.daysAbsent}', Colors.red),
            cell('Total', fmtHours(h.totalHours), Colors.black87),
          ]),
          const SizedBox(height: 8),
          Row(children: [
            cell('Regular', fmtHours(h.regularHours), Colors.black87),
            cell('Overtime', fmtHours(h.overtimeHours), Colors.deepOrange),
            cell('Regular/day', fmtHours(h.regularHoursPerDay), Colors.black54),
          ]),
        ]),
      ),
    );
  }
}
