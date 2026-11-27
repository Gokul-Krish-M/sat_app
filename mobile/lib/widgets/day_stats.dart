import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/models.dart';

/// 8.5 -> "8h 30m"; null -> "-".
String fmtHours(double? h) {
  if (h == null) return '-';
  final minutes = (h * 60).round();
  final hh = minutes ~/ 60, mm = minutes % 60;
  return mm == 0 ? '${hh}h' : '${hh}h ${mm}m';
}

String fmtTime(DateTime? t) => t == null ? '-' : DateFormat.jm().format(t);

(Color, String) statusLook(String status) => switch (status) {
      'present' => (Colors.green, 'Present'),
      'still_in' => (Colors.blue, 'Still in'),
      _ => (Colors.red, 'Absent'),
    };

class StatusChip extends StatelessWidget {
  const StatusChip(this.status, {super.key});
  final String status;

  @override
  Widget build(BuildContext context) {
    final (color, label) = statusLook(status);
    return Chip(
      label: Text(label, style: const TextStyle(color: Colors.white, fontSize: 12)),
      backgroundColor: color,
      visualDensity: VisualDensity.compact,
      padding: EdgeInsets.zero,
    );
  }
}

/// Clock-in / clock-out / total / regular / overtime / status for one day.
class DayStatsCard extends StatelessWidget {
  const DayStatsCard({super.key, required this.stats});
  final DayStats stats;

  @override
  Widget build(BuildContext context) {
    final s = stats;
    Widget cell(String label, String value, {Color? color}) => Expanded(
          child: Column(children: [
            Text(value,
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: color)),
            Text(label, style: Theme.of(context).textTheme.bodySmall),
          ]),
        );
    return Card(
      margin: const EdgeInsets.all(12),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 8),
        child: Column(children: [
          Row(children: [
            cell('Clock in', fmtTime(s.inTime)),
            cell('Clock out', fmtTime(s.outTime)),
            Expanded(child: Center(child: StatusChip(s.status))),
          ]),
          const Divider(),
          Row(children: [
            cell('Total', fmtHours(s.hours)),
            cell('Regular', fmtHours(s.regularHours)),
            cell('Overtime', fmtHours(s.overtimeHours),
                color: (s.overtimeHours ?? 0) > 0 ? Colors.deepOrange : null),
          ]),
          if (s.status == 'still_in')
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text('Hours are counted after clock-out.',
                  style: Theme.of(context).textTheme.bodySmall),
            ),
        ]),
      ),
    );
  }
}

/// One line of a history list: date, in/out, hours, status.
class HistoryDayTile extends StatelessWidget {
  const HistoryDayTile({super.key, required this.day, this.onTap});
  final HistoryDay day;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final d = day;
    final times = d.inTime == null ? 'No clock-in' : '${fmtTime(d.inTime)} → ${fmtTime(d.outTime)}';
    final hours = d.hours == null
        ? ''
        : '  ·  ${fmtHours(d.hours)}'
            '${(d.overtimeHours ?? 0) > 0 ? ' (OT ${fmtHours(d.overtimeHours)})' : ''}';
    return ListTile(
      leading: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
        Text(DateFormat.d().format(d.date),
            style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
        Text(DateFormat.E().format(d.date), style: Theme.of(context).textTheme.bodySmall),
      ]),
      title: Text('$times$hours'),
      subtitle: d.hours == null
          ? null
          : Text('Regular ${fmtHours(d.regularHours)} · Overtime ${fmtHours(d.overtimeHours)}'),
      trailing: StatusChip(d.status),
      onTap: onTap,
    );
  }
}
