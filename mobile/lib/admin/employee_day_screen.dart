import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../widgets/auth_image.dart';
import '../widgets/day_stats.dart';
import '../widgets/history_screen.dart';

/// Admin: one employee's month-by-month history (tap a day for its details).
void openEmployeeHistory(BuildContext context, ApiClient api, int userId, String name) {
  Navigator.of(context).push(MaterialPageRoute(
    builder: (_) => HistoryScreen(
      title: name,
      load: (from, to) => api.userHistory(userId, from, to),
      openDay: (ctx, day, stats) => Navigator.of(ctx).push(MaterialPageRoute(
        builder: (_) =>
            EmployeeDayScreen(api: api, userId: userId, name: name, day: day, stats: stats),
      )),
    ),
  ));
}

/// One employee on one day: clock-in/out, hours, regular, overtime, status, and all
/// clock attempts (accepted and rejected) with the selfies, for spot-checks.
class EmployeeDayScreen extends StatelessWidget {
  const EmployeeDayScreen({
    super.key,
    required this.api,
    required this.userId,
    required this.name,
    required this.day,
    this.stats,
  });
  final ApiClient api;
  final int userId;
  final String name;
  final DateTime day;
  final DayStats? stats;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text('$name · ${DateFormat.yMMMd().format(day)}'),
        actions: [
          IconButton(
            tooltip: 'Monthly history',
            icon: const Icon(Icons.history),
            onPressed: () => openEmployeeHistory(context, api, userId, name),
          ),
        ],
      ),
      body: FutureBuilder(
        future: Future.wait([
          api.userEvents(userId, day),
          if (stats == null) api.userHistory(userId, day, day),
        ]),
        builder: (context, snap) {
          if (snap.hasError) return Center(child: Text('${snap.error}'));
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final events = snap.data![0] as List<AttendanceEvent>;
          var s = stats;
          if (s == null) {
            final days = (snap.data![1] as AttendanceHistory).days;
            s = days.isEmpty ? null : days.first;
          }
          return ListView(padding: const EdgeInsets.only(bottom: 12), children: [
            if (s != null) DayStatsCard(stats: s),
            if (events.isEmpty)
              const Padding(
                padding: EdgeInsets.all(24),
                child: Text('No clock-ins on this day.', textAlign: TextAlign.center),
              ),
            for (final e in events) ...[
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12),
                child: _EventTile(api: api, event: e),
              ),
              const Divider(),
            ],
          ]);
        },
      ),
    );
  }
}

class _EventTile extends StatelessWidget {
  const _EventTile({required this.api, required this.event});
  final ApiClient api;
  final AttendanceEvent event;

  static const _reasons = {
    'no_match': 'Face did not match',
    'ambiguous': 'Looks like another employee',
    'liveness': 'Liveness check failed',
    'replay': 'Replayed / copied photo',
  };

  @override
  Widget build(BuildContext context) {
    final e = event;
    return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      GestureDetector(
        onTap: e.selfieUrl == null
            ? null
            : () => showDialog(
                context: context,
                builder: (_) => Dialog(child: AuthImage(api, e.selfieUrl, fit: BoxFit.contain))),
        child: ClipRRect(
            borderRadius: BorderRadius.circular(8),
            child: AuthImage(api, e.selfieUrl, size: 80)),
      ),
      const SizedBox(width: 12),
      Expanded(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Icon(e.accepted ? Icons.check_circle : Icons.cancel,
                color: e.accepted ? Colors.green : Colors.red, size: 20),
            const SizedBox(width: 6),
            Text('${e.type}  ${DateFormat.jm().format(e.ts)}',
                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
          ]),
          if (!e.accepted)
            Text(_reasons[e.reason] ?? 'Rejected', style: const TextStyle(color: Colors.red)),
          Text('Phone: ${e.deviceOwnerName}'),
          Text('Check: ${e.liveness.isEmpty ? '-' : e.liveness}'
              '${e.distance != null ? ' · match distance ${e.distance!.toStringAsFixed(2)}' : ''}',
              style: Theme.of(context).textTheme.bodySmall),
        ]),
      ),
    ]);
  }
}
