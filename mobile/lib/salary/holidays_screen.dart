import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api/api_client.dart';
import '../auth/two_factor.dart';
import 'salary_models.dart';

/// National holidays used for holiday pay (₹200 per holiday worked).
class HolidaysScreen extends StatefulWidget {
  const HolidaysScreen({super.key, required this.api});
  final ApiClient api;

  @override
  State<HolidaysScreen> createState() => _HolidaysScreenState();
}

class _HolidaysScreenState extends State<HolidaysScreen> {
  int _year = DateTime.now().year;
  late Future<List<Holiday>> _list = widget.api.holidays(_year);

  void _load() => setState(() {
        _list = widget.api.holidays(_year);
      });

  void _snack(String m) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  Future<void> _add() async {
    final day = await showDatePicker(
        context: context,
        initialDate: DateTime(_year, DateTime.now().month, DateTime.now().day),
        firstDate: DateTime(2020),
        lastDate: DateTime(2100));
    if (day == null || !mounted) return;
    final name = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Holiday on ${DateFormat.yMMMd().format(day)}'),
        content: TextField(
            controller: name,
            autofocus: true,
            maxLength: 80,
            decoration: const InputDecoration(labelText: 'Name')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Add')),
        ],
      ),
    );
    if (ok != true || name.text.trim().isEmpty) return;
    try {
      if (!mounted) return;
      final done = await withTwoFactor(context, widget.api,
          (code) => widget.api.addHoliday(day, name.text.trim(), totp: code).then((_) => true),
          purpose: 'Add holiday');
      if (done != true) return;
      if (day.year != _year) _year = day.year;
      _load();
    } on ApiException catch (e) {
      _snack(e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('National holidays')),
      floatingActionButton: FloatingActionButton(onPressed: _add, child: const Icon(Icons.add)),
      body: Column(children: [
        Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          IconButton(
              icon: const Icon(Icons.chevron_left),
              onPressed: () {
                _year--;
                _load();
              }),
          Text('$_year', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
          IconButton(
              icon: const Icon(Icons.chevron_right),
              onPressed: () {
                _year++;
                _load();
              }),
        ]),
        Expanded(
          child: FutureBuilder<List<Holiday>>(
            future: _list,
            builder: (context, snap) {
              if (snap.hasError) return Center(child: Text('${snap.error}'));
              if (!snap.hasData) return const Center(child: CircularProgressIndicator());
              final hs = snap.data!;
              if (hs.isEmpty) return const Center(child: Text('No holidays set for this year.'));
              return ListView(children: [
                for (final h in hs)
                  ListTile(
                    leading: const Icon(Icons.flag),
                    title: Text(h.name),
                    subtitle: Text(DateFormat.yMMMMEEEEd().format(h.day)),
                    trailing: IconButton(
                      icon: const Icon(Icons.delete_outline),
                      onPressed: () async {
                        try {
                          final done = await withTwoFactor(
                              context,
                              widget.api,
                              (code) =>
                                  widget.api.deleteHoliday(h.id, totp: code).then((_) => true),
                              purpose: 'Remove holiday ${h.name}');
                          if (done == true) _load();
                        } on ApiException catch (e) {
                          _snack(e.message);
                        }
                      },
                    ),
                  ),
              ]);
            },
          ),
        ),
      ]),
    );
  }
}
