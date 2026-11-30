import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../auth/session.dart';
import 'holidays_screen.dart';
import 'salary_math.dart';
import 'salary_models.dart';
import 'salary_slip_screen.dart';

/// Admin → Salary: every employee on the payroll as a card. Tap one for the slip.
class SalaryHome extends StatefulWidget {
  const SalaryHome({super.key, required this.session});
  final Session session;

  @override
  State<SalaryHome> createState() => _SalaryHomeState();
}

class _SalaryHomeState extends State<SalaryHome> {
  late Future<List<SalaryEmployee>> _employees = _api.salaryEmployees();

  ApiClient get _api => widget.session.api;

  void _reload() => setState(() => _employees = _api.salaryEmployees());

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Salary Calculator'),
        actions: [
          IconButton(
            tooltip: 'National holidays',
            icon: const Icon(Icons.event),
            onPressed: () => Navigator.of(context).push(
                MaterialPageRoute(builder: (_) => HolidaysScreen(api: _api))),
          ),
          IconButton(icon: const Icon(Icons.refresh), onPressed: _reload),
        ],
      ),
      body: FutureBuilder<List<SalaryEmployee>>(
        future: _employees,
        builder: (context, snap) {
          if (snap.hasError) {
            return Center(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Text('${snap.error}'),
                TextButton(onPressed: _reload, child: const Text('Retry')),
              ]),
            );
          }
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final emps = snap.data!;
          if (emps.isEmpty) {
            return const Center(child: Text('No employees on the payroll yet.'));
          }
          // Fixed card height that grows with the phone's font size (a width-based
          // aspect ratio overflowed on narrow screens / large fonts).
          return EmployeeCardGrid(
            employees: emps,
            onTap: (e) async {
              await Navigator.of(context).push(MaterialPageRoute(
                  builder: (_) => SalarySlipScreen(api: _api, employee: e)));
              _reload(); // rates may have changed
            },
          );
        },
      ),
    );
  }
}

/// The payroll employees as tappable cards.
class EmployeeCardGrid extends StatelessWidget {
  const EmployeeCardGrid({super.key, required this.employees, required this.onTap});
  final List<SalaryEmployee> employees;
  final void Function(SalaryEmployee) onTap;

  @override
  Widget build(BuildContext context) {
    // Fixed card height that grows with the phone's font size (a width-based aspect
    // ratio overflowed by a few pixels on narrow screens / large fonts).
    final scale = MediaQuery.textScalerOf(context).scale(1).clamp(1.0, 2.0);
    return GridView.builder(
      padding: const EdgeInsets.all(12),
      gridDelegate: SliverGridDelegateWithMaxCrossAxisExtent(
          maxCrossAxisExtent: 220,
          mainAxisExtent: 124 * scale,
          crossAxisSpacing: 8,
          mainAxisSpacing: 8),
      itemCount: employees.length,
      itemBuilder: (_, i) =>
          _EmployeeCard(emp: employees[i], onTap: () => onTap(employees[i])),
    );
  }
}

class _EmployeeCard extends StatelessWidget {
  const _EmployeeCard({required this.emp, required this.onTap});
  final SalaryEmployee emp;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final c = emp.config;
    final wage = parseScaled(c.dailyWage, 3) ?? 0;
    return Card(
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              CircleAvatar(radius: 14, child: Text(emp.name.trim()[0])),
              const SizedBox(width: 8),
              Expanded(
                child: Text(emp.empCode,
                    textAlign: TextAlign.right,
                    overflow: TextOverflow.ellipsis,
                    style: Theme.of(context).textTheme.bodySmall),
              ),
            ]),
            const SizedBox(height: 6),
            // The name takes whatever space is left and never pushes the card open.
            Expanded(
              child: Text(emp.name,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
            ),
            Text('${rupees((wage + 5) ~/ 10)} / day',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: Theme.of(context).textTheme.bodySmall),
          ]),
        ),
      ),
    );
  }
}
