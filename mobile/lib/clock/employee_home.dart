import 'dart:async';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/models.dart';
import '../auth/session.dart';
import '../widgets/auth_image.dart';
import '../widgets/day_stats.dart';
import 'clock_flow.dart';
import 'my_attendance.dart';

/// One stretch of work: an IN and its OUT (null while still clocked in).
class WorkSession {
  WorkSession(this.inTime, this.outTime);
  final DateTime? inTime; // null: the IN was before today (night shift)
  final DateTime? outTime;

  Duration worked(DateTime now) {
    final start = inTime ?? DateTime(now.year, now.month, now.day);
    return (outTime ?? now).difference(start);
  }
}

/// Today's IN/OUT events as work sessions. Employees may clock out (errand, lunch) and
/// back in any number of times; time between an OUT and the next IN isn't worked.
List<WorkSession> sessionsOf(List<AttendanceEvent> events) {
  final out = <WorkSession>[];
  DateTime? openIn;
  var first = true;
  for (final e in events) {
    if (e.type == 'IN') {
      if (openIn != null) out.add(WorkSession(openIn, null)); // missing OUT
      openIn = e.ts;
    } else {
      if (openIn != null || first) out.add(WorkSession(openIn, e.ts));
      openIn = null;
    }
    first = false;
  }
  if (openIn != null) out.add(WorkSession(openIn, null));
  return out;
}

String fmtDuration(Duration d) {
  final m = d.inMinutes < 0 ? 0 : d.inMinutes;
  return m < 60 ? '$m min' : '${m ~/ 60} h ${(m % 60).toString().padLeft(2, '0')} min';
}

/// Employee home: one huge camera button, today's IN/OUT list, and — on a
/// shared phone — a second button to clock in staff who have no phone.
class EmployeeHome extends StatefulWidget {
  const EmployeeHome({super.key, required this.session});
  final Session session;

  @override
  State<EmployeeHome> createState() => _EmployeeHomeState();
}

class _EmployeeHomeState extends State<EmployeeHome> {
  List<AttendanceEvent> _today = [];
  DayStats? _todayStats;
  ClockStatus? _status;
  Timer? _tick; // keeps "Worked today" counting while clocked in

  @override
  void initState() {
    super.initState();
    _tick = Timer.periodic(const Duration(minutes: 1), (_) {
      if (mounted) setState(() {});
    });
    ensureLocationPermission();
    _load();
  }

  @override
  void dispose() {
    _tick?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      await widget.session.refresh(); // picks up "shared phone" changes
      final api = widget.session.api;
      final now = DateTime.now();
      final today = DateTime(now.year, now.month, now.day);
      final events = await api.myToday();
      ClockStatus? status;
      try {
        status = await api.myStatus();
      } catch (_) {} // older server: fall back to today's events
      final history = await api.myHistory(today, today);
      if (mounted) {
        setState(() {
          _today = events;
          _status = status;
          _todayStats = history.days.isEmpty ? null : history.days.first;
        });
      }
    } catch (_) {}
  }

  Future<void> _clockSelf() async {
    await runClockFlow(context, widget.session.api);
    _load();
  }

  Future<void> _clockOther() async {
    await Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => SharedStaffScreen(session: widget.session),
    ));
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.session;
    final user = s.user!;
    final clockedIn = _status?.clockedIn ?? (_today.isNotEmpty && _today.last.type == 'IN');
    final since = _status?.since ?? (_today.isEmpty ? null : _today.last.ts);
    final sessions = sessionsOf(_today);
    final now = DateTime.now();
    final worked = sessions.fold(Duration.zero, (sum, w) => sum + w.worked(now));
    final scheme = Theme.of(context).colorScheme;
    // Clock-in only on the employee's own registered phone; elsewhere just viewing.
    final shared = s.canClock && (s.device?.isShared ?? false);

    return Scaffold(
      appBar: AppBar(
        title: Text(user.name),
        actions: [
          IconButton(
              tooltip: 'My attendance',
              icon: const Icon(Icons.history),
              onPressed: () => openMyAttendance(context, s.api)),
          IconButton(icon: const Icon(Icons.refresh), onPressed: _load),
          IconButton(icon: const Icon(Icons.logout), onPressed: () => _confirmLogout(context)),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.all(24), children: [
          const SizedBox(height: 16),
          if (!s.canClock)
            Card(
              color: Theme.of(context).colorScheme.secondaryContainer,
              child: ListTile(
                leading: const Icon(Icons.phonelink_lock, size: 36),
                title: const Text('Clock-in is off on this phone'),
                subtitle: Text(s.clockNote),
              ),
            )
          else ...[
            // Where they stand right now, in words and colour.
            Card(
              color: clockedIn ? Colors.green.shade50 : scheme.surfaceContainerHighest,
              child: ListTile(
                leading: Icon(clockedIn ? Icons.work : Icons.work_off,
                    size: 36, color: clockedIn ? Colors.green.shade800 : scheme.onSurfaceVariant),
                title: Text(
                    clockedIn
                        ? 'You are clocked in'
                        : _today.isEmpty
                            ? 'Not clocked in yet today'
                            : 'You are clocked out',
                    style: TextStyle(
                        fontWeight: FontWeight.bold,
                        color: clockedIn ? Colors.green.shade900 : null)),
                subtitle: Text([
                  if (since != null && (clockedIn || _today.isNotEmpty))
                    'Since ${DateFormat.jm().format(since)}',
                  if (!clockedIn && _today.isNotEmpty) 'Back from a break? Clock in again.',
                  if (sessions.isNotEmpty) 'Worked today: ${fmtDuration(worked)}',
                ].join('\n'),
                    // The light green card stays light in dark mode too: keep the text dark.
                    style: clockedIn ? const TextStyle(color: Colors.black87) : null),
              ),
            ),
            const SizedBox(height: 24),
            Center(
              child: SizedBox(
                width: 220,
                height: 220,
                child: FilledButton(
                  style: FilledButton.styleFrom(
                    shape: const CircleBorder(),
                    backgroundColor: clockedIn ? Colors.red.shade700 : Colors.green.shade700,
                    foregroundColor: Colors.white,
                  ),
                  onPressed: user.enrolled ? _clockSelf : null,
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    const Icon(Icons.face, size: 72),
                    const SizedBox(height: 4),
                    Icon(clockedIn ? Icons.logout : Icons.login, size: 36),
                    const SizedBox(height: 4),
                    FittedBox(
                      child: Text(clockedIn ? 'CLOCK OUT' : 'CLOCK IN',
                          style: const TextStyle(fontSize: 24, fontWeight: FontWeight.bold)),
                    ),
                  ]),
                ),
              ),
            ),
          ],
          if (!user.enrolled && s.canClock)
            const Padding(
              padding: EdgeInsets.only(top: 16),
              child: Text('Your face is not enrolled yet. Please see the admin.',
                  textAlign: TextAlign.center),
            ),
          if (shared) ...[
            const SizedBox(height: 24),
            Center(
              child: OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16)),
                icon: const Icon(Icons.groups, size: 40),
                label: const Text('Clock in someone else', style: TextStyle(fontSize: 18)),
                onPressed: _clockOther,
              ),
            ),
          ],
          const SizedBox(height: 24),
          if (_todayStats != null) DayStatsCard(stats: _todayStats!),
          if (sessions.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
              child: Text('Today', style: Theme.of(context).textTheme.titleMedium),
            ),
          for (final w in sessions)
            ListTile(
              leading: Icon(w.outTime == null ? Icons.timelapse : Icons.check_circle,
                  color: w.outTime == null ? Colors.green : scheme.onSurfaceVariant, size: 32),
              title: Text(
                  '${w.inTime == null ? 'Yesterday' : DateFormat.jm().format(w.inTime!)}'
                  ' – ${w.outTime == null ? 'now' : DateFormat.jm().format(w.outTime!)}',
                  style: const TextStyle(fontWeight: FontWeight.bold)),
              trailing: Text(fmtDuration(w.worked(now)), style: const TextStyle(fontSize: 16)),
            ),
          const SizedBox(height: 16),
          Center(
            child: OutlinedButton.icon(
              icon: const Icon(Icons.calendar_month),
              label: const Text('My attendance history'),
              onPressed: () => openMyAttendance(context, s.api),
            ),
          ),
        ]),
      ),
    );
  }

  Future<void> _confirmLogout(BuildContext context) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Log out?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Log out')),
        ],
      ),
    );
    if (ok == true) widget.session.logout();
  }
}

/// On a shared phone: pick a no-phone employee by photo, then hand them the phone.
class SharedStaffScreen extends StatefulWidget {
  const SharedStaffScreen({super.key, required this.session});
  final Session session;

  @override
  State<SharedStaffScreen> createState() => _SharedStaffScreenState();
}

class _SharedStaffScreenState extends State<SharedStaffScreen> {
  late Future<List<AppUser>> _staff = widget.session.api.sharedStaff();

  @override
  Widget build(BuildContext context) {
    final api = widget.session.api;
    return Scaffold(
      appBar: AppBar(title: const Text('Who is clocking in?')),
      body: FutureBuilder(
        future: _staff,
        builder: (context, snap) {
          if (snap.hasError) {
            return Center(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Text('${snap.error}'),
                IconButton(
                    icon: const Icon(Icons.refresh),
                    onPressed: () => setState(() {
                          _staff = api.sharedStaff();
                        })),
              ]),
            );
          }
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final staff = snap.data!;
          if (staff.isEmpty) return const Center(child: Text('No staff without a phone.'));
          return GridView.count(
            padding: const EdgeInsets.all(16),
            crossAxisCount: 2,
            mainAxisSpacing: 16,
            crossAxisSpacing: 16,
            children: [
              for (final u in staff)
                Card(
                  clipBehavior: Clip.antiAlias,
                  child: InkWell(
                    onTap: u.enrolled ? () => runClockFlow(context, api, forUser: u) : null,
                    child: Column(children: [
                      Expanded(
                          child: SizedBox(
                              width: double.infinity, child: AuthImage(api, u.enrolled ? u.photoPath : null))),
                      Padding(
                        padding: const EdgeInsets.all(8),
                        child: Text(u.name,
                            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
                      ),
                    ]),
                  ),
                ),
            ],
          );
        },
      ),
    );
  }
}
