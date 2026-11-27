import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../widgets/day_stats.dart';
import '../widgets/history_screen.dart';

/// The logged-in employee's own attendance history. The API endpoints used here
/// (/attendance/me/...) take no user id: the server always returns the caller's data.
void openMyAttendance(BuildContext context, ApiClient api) {
  Navigator.of(context).push(MaterialPageRoute(
    builder: (_) => HistoryScreen(
      title: 'My attendance',
      load: api.myHistory,
      openDay: (ctx, day, stats) => Navigator.of(ctx).push(MaterialPageRoute(
        builder: (_) => MyDayScreen(api: api, day: day, stats: stats),
      )),
    ),
  ));
}

class MyDayScreen extends StatelessWidget {
  const MyDayScreen({super.key, required this.api, required this.day, this.stats});
  final ApiClient api;
  final DateTime day;
  final DayStats? stats;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(DateFormat.yMMMEd().format(day))),
      body: FutureBuilder(
        future: Future.wait([
          api.myDay(day),
          if (stats == null) api.myHistory(day, day),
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
          return ListView(children: [
            if (s != null)
              DayStatsCard(stats: s)
            else
              const Padding(
                padding: EdgeInsets.all(24),
                child: Text('No attendance record for this day.', textAlign: TextAlign.center),
              ),
            for (final e in events)
              ListTile(
                leading: Icon(e.type == 'IN' ? Icons.login : Icons.logout,
                    color: e.type == 'IN' ? Colors.green : Colors.orange, size: 32),
                title: Text(e.type, style: const TextStyle(fontWeight: FontWeight.bold)),
                subtitle: e.clockedByName.isEmpty ? null : Text('Phone: ${e.deviceOwnerName}'),
                trailing: Text(DateFormat.jm().format(e.ts), style: const TextStyle(fontSize: 18)),
              ),
          ]);
        },
      ),
    );
  }
}
