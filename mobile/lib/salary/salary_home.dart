import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../admin/admin_menu.dart';
import '../api/api_client.dart';
import '../api/models.dart';
import '../auth/session.dart';
import '../widgets/search_field.dart';
import 'holidays_screen.dart';
import 'salary_math.dart';
import 'salary_models.dart';
import 'salary_slip_screen.dart';

/// Admin → Salary: everyone on the payroll. Tap one for this month's slip.
class SalaryHome extends StatefulWidget {
  const SalaryHome({super.key, required this.session, this.visible = true, this.api});
  final Session session;

  /// Overrides the session's API client (tests).
  final ApiClient? api;

  /// The tab is on screen. The list reloads each time it becomes visible, so changes
  /// made elsewhere (e.g. a new employee) show up.
  final bool visible;

  @override
  State<SalaryHome> createState() => _SalaryHomeState();
}

class _SalaryHomeState extends State<SalaryHome> {
  late Future<List<SalaryEmployee>> _employees = _api.salaryEmployees();
  String _query = '';

  ApiClient get _api => widget.api ?? widget.session.api;

  @override
  void didUpdateWidget(SalaryHome old) {
    super.didUpdateWidget(old);
    if (widget.visible && !old.visible) _reload();
  }

  Future<List<SalaryEmployee>> _reload() {
    final f = _api.salaryEmployees();
    setState(() {
      _employees = f; // block body: an arrow would return the Future to setState
    });
    return f;
  }

  void _snack(String m) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  Future<void> _openSlip(SalaryEmployee e) async {
    await Navigator.of(context)
        .push(MaterialPageRoute(builder: (_) => SalarySlipScreen(api: _api, employee: e)));
    if (mounted) _reload(); // rates may have changed
  }

  /// Pick an employee who has no salary rates yet, set their first rates, then open
  /// their slip.
  Future<void> _addToPayroll() async {
    final List<AppUser> all;
    final List<SalaryEmployee> onPayroll;
    try {
      (all, onPayroll) = await (_api.employees(), _api.salaryEmployees()).wait;
    } on ParallelWaitError catch (e) {
      _snack('${(e.errors.$1 ?? e.errors.$2)}');
      return;
    }
    if (!mounted) return;
    final ids = onPayroll.map((e) => e.userId).toSet();
    final candidates =
        all.where((u) => !u.isAdmin && u.active && !ids.contains(u.id)).toList();
    if (candidates.isEmpty) {
      _snack('Every active employee is already on the payroll. '
          'Add new staff in the Employees tab first.');
      return;
    }
    final picked = await showModalBottomSheet<AppUser>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (c) => _PayrollPicker(candidates: candidates),
    );
    if (picked == null || !mounted) return;
    final saved = await editRates(context, api: _api, userId: picked.id, name: picked.name);
    if (saved == null || !mounted) return;
    _snack('${picked.name} added to the payroll');
    final list = await _reload();
    if (!mounted) return;
    final added = list.where((e) => e.userId == picked.id).firstOrNull;
    if (added != null) _openSlip(added);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Payroll'),
        bottom: SearchBarBottom(
          hint: 'Search name or EMP number',
          onChanged: (q) => setState(() => _query = q),
        ),
        actions: [
          TextButton.icon(
            icon: const Icon(Icons.event),
            label: const Text('Holidays'),
            onPressed: () => Navigator.of(context).push(
                MaterialPageRoute(builder: (_) => HolidaysScreen(api: _api))),
          ),
          AdminMenu(session: widget.session),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _addToPayroll,
        icon: const Icon(Icons.person_add_alt),
        label: const Text('Add to payroll'),
      ),
      body: FutureBuilder<List<SalaryEmployee>>(
        future: _employees,
        builder: (context, snap) {
          if (snap.hasError && snap.connectionState == ConnectionState.done) {
            return Center(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Text('${snap.error}', textAlign: TextAlign.center),
                TextButton(onPressed: _reload, child: const Text('Retry')),
              ]),
            );
          }
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final emps = snap.data!;
          final shown =
              emps.where((e) => matchesQuery(_query, [e.name, e.empCode])).toList();
          return RefreshIndicator(
            onRefresh: _reload,
            child: PayrollList(
              employees: shown,
              total: emps.length,
              onTap: _openSlip,
            ),
          );
        },
      ),
    );
  }
}

/// The payroll as a list, under a summary header.
class PayrollList extends StatelessWidget {
  const PayrollList(
      {super.key, required this.employees, required this.onTap, int? total, this.onSearch})
      : total = total ?? employees.length;
  final List<SalaryEmployee> employees;
  final int total;
  final void Function(SalaryEmployee) onTap;
  final ValueChanged<String>? onSearch;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return ListView(
      physics: const AlwaysScrollableScrollPhysics(),
      // Bottom room so the "Add to payroll" button never covers the last row.
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 96),
      children: [
        _Header(total: total),
        if (onSearch != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: TextField(
              onChanged: onSearch,
              decoration: InputDecoration(
                hintText: 'Search name or employee number',
                prefixIcon: const Icon(Icons.search),
                isDense: true,
                filled: true,
                fillColor: cs.surfaceContainerHigh,
                border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(28), borderSide: BorderSide.none),
              ),
            ),
          ),
        const SizedBox(height: 12),
        if (total == 0)
          const _Empty()
        else if (employees.isEmpty)
          const Padding(
              padding: EdgeInsets.all(24),
              child: Text('No match.', textAlign: TextAlign.center))
        else
          Card(
            margin: EdgeInsets.zero,
            elevation: 0,
            color: cs.surfaceContainerLow,
            clipBehavior: Clip.antiAlias,
            shape: RoundedRectangleBorder(
                side: BorderSide(color: cs.outlineVariant),
                borderRadius: BorderRadius.circular(16)),
            child: Column(children: [
              for (var i = 0; i < employees.length; i++) ...[
                if (i > 0) Divider(height: 1, indent: 72, color: cs.outlineVariant),
                _EmployeeRow(emp: employees[i], onTap: () => onTap(employees[i])),
              ],
            ]),
          ),
      ],
    );
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.total});
  final int total;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final on = cs.onPrimaryContainer;
    return Card(
      margin: EdgeInsets.zero,
      elevation: 0,
      color: cs.primaryContainer,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(DateFormat.yMMMM().format(DateTime.now()).toUpperCase(),
                  style: TextStyle(
                      fontSize: 12,
                      letterSpacing: 1.2,
                      fontWeight: FontWeight.w600,
                      color: on.withValues(alpha: 0.75))),
              const SizedBox(height: 6),
              Text('$total ${total == 1 ? 'employee' : 'employees'} on payroll',
                  style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: on)),
              const SizedBox(height: 4),
              Text('Tap someone to prepare and finalize their salary slip.',
                  style: TextStyle(fontSize: 13, color: on.withValues(alpha: 0.8))),
            ]),
          ),
          const SizedBox(width: 12),
          Icon(Icons.account_balance_wallet_outlined, size: 40, color: on.withValues(alpha: 0.6)),
        ]),
      ),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty();

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 48, horizontal: 24),
      child: Column(children: [
        Icon(Icons.groups_outlined, size: 56, color: cs.onSurfaceVariant),
        const SizedBox(height: 12),
        Text('No one on the payroll yet', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 6),
        Text('Tap "Add to payroll" to set an employee\'s shift and salary rates.',
            textAlign: TextAlign.center, style: TextStyle(color: cs.onSurfaceVariant)),
      ]),
    );
  }
}

class _Initials extends StatelessWidget {
  const _Initials(this.name);
  final String name;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final parts = name.trim().split(RegExp(r'[\s.]+')).where((p) => p.isNotEmpty).toList();
    final text = parts.isEmpty
        ? '?'
        : (parts.length == 1 ? parts[0][0] : '${parts[0][0]}${parts.last[0]}').toUpperCase();
    return CircleAvatar(
      radius: 20,
      backgroundColor: cs.secondaryContainer,
      foregroundColor: cs.onSecondaryContainer,
      child: Text(text, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14)),
    );
  }
}

class _EmployeeRow extends StatelessWidget {
  const _EmployeeRow({required this.emp, required this.onTap});
  final SalaryEmployee emp;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final c = emp.config;
    final wage = parseScaled(c.dailyWage, 3) ?? 0;
    final sub = TextStyle(fontSize: 12, color: cs.onSurfaceVariant);
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        child: Row(children: [
          _Initials(emp.name),
          const SizedBox(width: 16),
          Expanded(
            flex: 3,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(emp.name,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15)),
              const SizedBox(height: 2),
              Text(
                  [emp.empCode, '${cleanDecimal(c.shiftHours)} h shift', if (!emp.active) 'Inactive']
                      .join(' · '),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: sub),
            ]),
          ),
          const SizedBox(width: 8),
          // Large wages / large system fonts shrink to fit instead of overflowing.
          Flexible(
            flex: 2,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              alignment: Alignment.centerRight,
              child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Text(rupees((wage + 5) ~/ 10),
                    style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
                Text('per day', style: sub),
              ]),
            ),
          ),
          const SizedBox(width: 4),
          Icon(Icons.chevron_right, color: cs.onSurfaceVariant),
        ]),
      ),
    );
  }
}


/// Bottom sheet: employees not on the payroll yet, with a search box.
class _PayrollPicker extends StatefulWidget {
  const _PayrollPicker({required this.candidates});
  final List<AppUser> candidates;

  @override
  State<_PayrollPicker> createState() => _PayrollPickerState();
}

class _PayrollPickerState extends State<_PayrollPicker> {
  String _query = '';

  @override
  Widget build(BuildContext context) {
    final shown = widget.candidates
        .where((u) => matchesQuery(_query, [u.name, u.empCode, u.mobile]))
        .toList();
    return Padding(
      // Keep the search box above the keyboard.
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * 0.7),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
              child: Row(children: [
                Expanded(
                  child: Text('Add to payroll', style: Theme.of(context).textTheme.titleLarge),
                ),
                Text('${widget.candidates.length} not on payroll',
                    style: Theme.of(context).textTheme.bodySmall),
              ]),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
              child: TextField(
                onChanged: (v) => setState(() => _query = v.trim()),
                decoration: InputDecoration(
                  hintText: 'Search name or EMP number',
                  prefixIcon: const Icon(Icons.search),
                  isDense: true,
                  filled: true,
                  border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(28), borderSide: BorderSide.none),
                ),
              ),
            ),
            Flexible(
              child: shown.isEmpty
                  ? Padding(
                      padding: const EdgeInsets.all(24),
                      child: Text('No employee matches "$_query"'),
                    )
                  : ListView(shrinkWrap: true, children: [
                      for (final u in shown)
                        ListTile(
                          leading: _Initials(u.name),
                          title: Text(u.name),
                          subtitle: Text(u.empCode),
                          trailing: const Icon(Icons.chevron_right),
                          onTap: () => Navigator.pop(context, u),
                        ),
                    ]),
            ),
          ]),
        ),
      ),
    );
  }
}
