import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';

import '../api/api_client.dart';
import 'salary_math.dart';
import 'salary_models.dart';

/// Editable lines: key -> (has quantity/rate, max quantity).
const _qtyLines = {'days': 31, 'holidays': 31, 'sundays': 31, 'overtime': 744};
const _maxRate = 1000000;
const _maxTransport = 10000000;

/// One employee's salary slip for a chosen month, laid out like the paper payslip.
class SalarySlipScreen extends StatefulWidget {
  const SalarySlipScreen({super.key, required this.api, required this.employee});
  final ApiClient api;
  final SalaryEmployee employee;

  @override
  State<SalarySlipScreen> createState() => _SalarySlipScreenState();
}

class _SalarySlipScreenState extends State<SalarySlipScreen> {
  late DateTime _month = DateTime(DateTime.now().year, DateTime.now().month);
  SalarySlip? _slip;
  String? _loadError;
  bool _loading = true, _busy = false;

  final _qty = {for (final k in _qtyLines.keys) k: TextEditingController()};
  final _rate = {for (final k in _qtyLines.keys) k: TextEditingController()};
  final _transport = TextEditingController();

  Timer? _debounce;
  String? _serverError; // backend validation / mismatch
  bool _checking = false;

  ApiClient get _api => widget.api;
  DateTime get _thisMonth => DateTime(DateTime.now().year, DateTime.now().month);

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _debounce?.cancel();
    for (final c in [..._qty.values, ..._rate.values, _transport]) {
      c.dispose();
    }
    super.dispose();
  }

  // ---------------------------------------------------------------- data

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _loadError = null;
      _serverError = null;
    });
    try {
      final s = await _api.salarySlip(widget.employee.userId, _month.year, _month.month);
      if (!mounted) return;
      _fill(s);
    } on ApiException catch (e) {
      if (mounted) setState(() => _loadError = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _fill(SalarySlip s, {bool auto = false}) {
    for (final k in _qtyLines.keys) {
      final l = s.line(k);
      _qty[k]!.text = cleanDecimal(auto ? l.autoQuantity : l.quantity);
      _rate[k]!.text = cleanDecimal(auto ? l.autoRate : l.rate);
    }
    final t = s.line('transport');
    _transport.text = cleanDecimal(auto ? t.autoAmount : t.amount);
    setState(() {
      _slip = s;
      _serverError = null;
    });
  }

  void _setMonth(DateTime m) {
    _month = DateTime(m.year, m.month);
    _load();
  }

  // ---------------------------------------------------------------- local maths

  String? _qtyError(String k) => validate(_qty[k]!.text, places: 2, max: _qtyLines[k]!);
  String? _rateError(String k) => validate(_rate[k]!.text, places: 3, max: _maxRate);
  String? get _transportError => validate(_transport.text, places: 2, max: _maxTransport);

  bool get _hasErrors =>
      _transportError != null ||
      _qtyLines.keys.any((k) => _qtyError(k) != null || _rateError(k) != null);

  int _linePaise(String k) {
    if (k == 'transport') return parseScaled(_transport.text, 2) ?? 0;
    final q = parseScaled(_qty[k]!.text, 2), r = parseScaled(_rate[k]!.text, 3);
    return (q == null || r == null) ? 0 : amountPaise(q, r);
  }

  int get _totalPaise =>
      ['days', 'transport', 'holidays', 'sundays', 'overtime'].fold(0, (a, k) => a + _linePaise(k));

  /// Only the values that differ from the calculated ones are sent as edits.
  Map<String, Map<String, String>> _overrides() {
    final s = _slip!;
    final out = <String, Map<String, String>>{};
    for (final k in _qtyLines.keys) {
      final l = s.line(k), m = <String, String>{};
      if (parseScaled(_qty[k]!.text, 2) != parseScaled(cleanDecimal(l.autoQuantity), 2)) {
        m['quantity'] = _qty[k]!.text.trim();
      }
      if (parseScaled(_rate[k]!.text, 3) != parseScaled(cleanDecimal(l.autoRate), 3)) {
        m['rate'] = _rate[k]!.text.trim();
      }
      if (m.isNotEmpty) out[k] = m;
    }
    final t = s.line('transport');
    if (parseScaled(_transport.text, 2) != parseScaled(cleanDecimal(t.autoAmount), 2)) {
      out['transport'] = {'amount': _transport.text.trim()};
    }
    return out;
  }

  bool get _edited => _slip != null && !_hasErrors && _overrides().isNotEmpty;

  void _changed(String _) {
    setState(() => _serverError = null);
    _debounce?.cancel();
    if (_hasErrors) return;
    _debounce = Timer(const Duration(milliseconds: 700), _serverCheck);
  }

  /// Backend validation of the same numbers; the totals must agree to the paisa.
  Future<void> _serverCheck() async {
    final s = _slip;
    if (s == null || s.finalized || _hasErrors) return;
    final localTotal = _totalPaise;
    setState(() => _checking = true);
    try {
      final r = await _api.calculateSalary(s.userId, s.year, s.month, _overrides());
      if (!mounted) return;
      final serverTotal = parseScaled(r.total, 2);
      setState(() => _serverError = serverTotal == _totalPaise || _totalPaise != localTotal
          ? null
          : 'Server total ${rupees(serverTotal ?? 0)} differs. Please re-check the values.');
    } on ApiException catch (e) {
      if (mounted) setState(() => _serverError = e.message);
    } finally {
      if (mounted) setState(() => _checking = false);
    }
  }

  // ---------------------------------------------------------------- actions

  Future<void> _save({required bool finalize}) async {
    final s = _slip!;
    if (finalize) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('Finalize salary slip?'),
          content: Text('${s.name} · ${DateFormat.yMMMM().format(_month)}\n'
              'Total ${rupees(_totalPaise)}\n\nA finalized slip is locked: later rate or '
              'attendance changes will not alter it.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Finalize')),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() => _busy = true);
    try {
      final r = finalize
          ? await _api.finalizeSalary(s.userId, s.year, s.month, _overrides())
          : await _api.saveSalaryDraft(s.userId, s.year, s.month, _overrides());
      if (!mounted) return;
      _fill(r);
      _snack(finalize ? 'Salary slip finalized' : 'Draft saved');
    } on ApiException catch (e) {
      if (mounted) setState(() => _serverError = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _snack(String m) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  Future<void> _editRates() async {
    final c = _slip?.config;
    if (c == null) return;
    final saved = await showDialog<bool>(
      context: context,
      builder: (_) => _RatesDialog(api: _api, userId: widget.employee.userId, config: c,
          name: widget.employee.name),
    );
    if (saved == true) {
      _snack('Rates saved for ${widget.employee.name}');
      _load();
    }
  }

  // ---------------------------------------------------------------- UI

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.employee.name),
        actions: [
          IconButton(
              tooltip: 'Edit salary rates',
              icon: const Icon(Icons.tune),
              onPressed: _slip == null ? null : _editRates),
        ],
      ),
      body: Column(children: [
        _monthBar(),
        Expanded(
          child: _loading
              ? const Center(child: CircularProgressIndicator())
              : _loadError != null
                  ? Center(
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Text(_loadError!, textAlign: TextAlign.center),
                      TextButton(onPressed: _load, child: const Text('Retry')),
                    ]))
                  : _body(_slip!),
        ),
      ]),
    );
  }

  Widget _monthBar() => Row(mainAxisAlignment: MainAxisAlignment.center, children: [
        IconButton(
            icon: const Icon(Icons.chevron_left),
            onPressed: () => _setMonth(DateTime(_month.year, _month.month - 1))),
        TextButton.icon(
          icon: const Icon(Icons.calendar_month),
          label: Text(DateFormat.yMMMM().format(_month),
              style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
          onPressed: () async {
            final d = await showDatePicker(
              context: context,
              initialDate: _month,
              firstDate: DateTime(2020),
              lastDate: DateTime.now(),
              initialDatePickerMode: DatePickerMode.year,
              helpText: 'Pick any day of the month',
            );
            if (d != null) _setMonth(d);
          },
        ),
        IconButton(
            icon: const Icon(Icons.chevron_right),
            onPressed: !_month.isBefore(_thisMonth)
                ? null
                : () => _setMonth(DateTime(_month.year, _month.month + 1))),
      ]);

  Widget _body(SalarySlip s) {
    final ro = s.finalized;
    return ListView(padding: const EdgeInsets.fromLTRB(8, 0, 8, 24), children: [
      _statusBar(s),
      for (final w in s.warnings)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
          child: Row(children: [
            const Icon(Icons.info_outline, size: 16, color: Colors.orange),
            const SizedBox(width: 6),
            Expanded(child: Text(w, style: Theme.of(context).textTheme.bodySmall)),
          ]),
        ),
      _payslip(s, ro),
      if (_serverError != null)
        Padding(
          padding: const EdgeInsets.all(8),
          child: Text(_serverError!, style: const TextStyle(color: Colors.red)),
        ),
      if (!ro) _actions(),
      _summary(s),
      _daily(s),
    ]);
  }

  Widget _statusBar(SalarySlip s) {
    final (color, label) = switch (s.status) {
      'finalized' => (Colors.green, 'Finalized'),
      'draft' => (Colors.orange, 'Draft saved'),
      _ => (Colors.blueGrey, 'Not saved'),
    };
    return Padding(
      padding: const EdgeInsets.all(8),
      child: Row(children: [
        Chip(
          label: Text(label, style: const TextStyle(color: Colors.white)),
          backgroundColor: color,
          visualDensity: VisualDensity.compact,
        ),
        const SizedBox(width: 8),
        if (s.finalized && s.finalizedAt != null)
          Flexible(
            child: Text('on ${DateFormat.yMMMd().add_jm().format(s.finalizedAt!)}',
                overflow: TextOverflow.ellipsis,
                style: Theme.of(context).textTheme.bodySmall),
          ),
        if (_checking) ...[
          const Spacer(),
          const SizedBox.square(dimension: 14, child: CircularProgressIndicator(strokeWidth: 2)),
          const SizedBox(width: 6),
          Text('checking…', style: Theme.of(context).textTheme.bodySmall),
        ],
      ]),
    );
  }

  Widget _payslip(SalarySlip s, bool ro) {
    final bold = const TextStyle(fontWeight: FontWeight.bold);
    Widget headerLine(String k, String v) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 2),
          child: Row(children: [
            SizedBox(width: 110, child: Text(k, style: bold)),
            Expanded(child: Text(v)),
          ]),
        );
    final total = _totalPaise;
    final cs = Theme.of(context).colorScheme;
    final head = bold.copyWith(color: cs.onPrimary);
    return Card(
      margin: const EdgeInsets.all(8),
      color: cs.surfaceContainerLow,
      elevation: 1,
      shape: RoundedRectangleBorder(
          side: BorderSide(color: cs.primary.withValues(alpha: 0.35)),
          borderRadius: BorderRadius.circular(12)),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text('SALARY SLIP',
              textAlign: TextAlign.center,
              style: TextStyle(
                  fontSize: 20,
                  fontWeight: FontWeight.bold,
                  letterSpacing: 2,
                  color: cs.primary)),
          const SizedBox(height: 10),
          headerLine('For the Month:', DateFormat.yMMMM().format(DateTime(s.year, s.month))),
          headerLine('Date:', DateFormat('dd-MM-yyyy').format(s.slipDate)),
          headerLine('Name:', s.name),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(8),
            child: Table(
              border: TableBorder.symmetric(
                  inside: BorderSide(color: cs.primary.withValues(alpha: 0.18))),
              columnWidths: const {
                0: FlexColumnWidth(2.3),
                1: FlexColumnWidth(1.5),
                2: FlexColumnWidth(1.6),
                3: FlexColumnWidth(1.9),
              },
              defaultVerticalAlignment: TableCellVerticalAlignment.middle,
              children: [
                TableRow(
                  decoration: BoxDecoration(color: cs.primary),
                  children: [
                    _cell(Text('Criteria', style: head)),
                    _cell(Text('Quantity', style: head, textAlign: TextAlign.center)),
                    _cell(Text('Rate (₹)', style: head, textAlign: TextAlign.center)),
                    _cell(Text('Amount (₹)', style: head, textAlign: TextAlign.right)),
                  ],
                ),
                _qtyRow(s, 'days', ro, _stripe(cs, 0)),
                TableRow(decoration: BoxDecoration(color: _stripe(cs, 1)), children: [
                  _cell(Text(s.line('transport').label)),
                  _cell(const Text('—', textAlign: TextAlign.center)),
                  _cell(const Text('—', textAlign: TextAlign.center)),
                  _cell(ro
                      ? Text(paiseToString(_linePaise('transport')), textAlign: TextAlign.right)
                      : _input(_transport, _transportError,
                          edited: _isEdited('transport', 'amount'))),
                ]),
                _qtyRow(s, 'holidays', ro || !(s.config['holiday_eligible'] as bool),
                    _stripe(cs, 2)),
                _qtyRow(s, 'sundays', ro || !(s.config['sunday_eligible'] as bool),
                    _stripe(cs, 3)),
                _qtyRow(s, 'overtime', ro, _stripe(cs, 4)),
                TableRow(
                  decoration: BoxDecoration(color: cs.primary),
                  children: [
                    _cell(Text('TOTAL', style: head)),
                    _cell(const SizedBox()),
                    _cell(const SizedBox()),
                    _cell(Text(paiseToString(total),
                        textAlign: TextAlign.right,
                        style: head.copyWith(fontSize: 15))),
                  ],
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Text(_hasErrors ? 'Fix the highlighted values' : amountInWords(total),
              style: TextStyle(
                  fontStyle: FontStyle.italic, color: _hasErrors ? Colors.red : null)),
          const SizedBox(height: 4),
          Text(rupees(total),
              textAlign: TextAlign.right,
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: cs.primary)),
        ]),
      ),
    );
  }

  bool _isEdited(String key, String field) {
    final l = _slip!.line(key);
    if (key == 'transport') {
      return parseScaled(_transport.text, 2) != parseScaled(cleanDecimal(l.autoAmount), 2);
    }
    final c = field == 'quantity' ? _qty[key]! : _rate[key]!;
    final auto = field == 'quantity' ? l.autoQuantity : l.autoRate;
    final places = field == 'quantity' ? 2 : 3;
    return parseScaled(c.text, places) != parseScaled(cleanDecimal(auto), places);
  }

  /// Alternating tinted rows (no plain white).
  Color _stripe(ColorScheme cs, int i) =>
      cs.primaryContainer.withValues(alpha: i.isEven ? 0.35 : 0.6);

  TableRow _qtyRow(SalarySlip s, String k, bool ro, Color color) =>
      TableRow(decoration: BoxDecoration(color: color), children: [
        _cell(Text(s.line(k).label)),
        _cell(ro
            ? Text(_qty[k]!.text, textAlign: TextAlign.center)
            : _input(_qty[k]!, _qtyError(k), edited: _isEdited(k, 'quantity'))),
        _cell(ro
            ? Text(_rate[k]!.text, textAlign: TextAlign.center)
            : _input(_rate[k]!, _rateError(k), edited: _isEdited(k, 'rate'))),
        _cell(Text(paiseToString(_linePaise(k)), textAlign: TextAlign.right)),
      ]);

  Widget _cell(Widget child) =>
      Padding(padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6), child: child);

  Widget _input(TextEditingController c, String? error, {required bool edited}) => TextField(
        controller: c,
        onChanged: _changed,
        textAlign: TextAlign.center,
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.]'))],
        style: TextStyle(fontSize: 14, color: edited ? Colors.deepOrange : null),
        decoration: InputDecoration(
          isDense: true,
          filled: true,
          fillColor: Theme.of(context).colorScheme.surfaceContainerHighest,
          contentPadding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
          border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(6),
              borderSide: BorderSide(
                  color: Theme.of(context).colorScheme.primary.withValues(alpha: 0.3))),
          enabledBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(6),
              borderSide: BorderSide(
                  color: Theme.of(context).colorScheme.primary.withValues(alpha: 0.3))),
          errorText: error,
          errorMaxLines: 2,
          errorStyle: const TextStyle(fontSize: 10),
        ),
      );

  Widget _actions() => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        child: Wrap(spacing: 8, runSpacing: 8, alignment: WrapAlignment.end, children: [
          OutlinedButton.icon(
            icon: const Icon(Icons.restart_alt),
            label: const Text('Reset to calculated'),
            onPressed: _busy || !_edited && !_hasErrors
                ? null
                : () {
                    _fill(_slip!, auto: true);
                    _changed('');
                  },
          ),
          OutlinedButton.icon(
            icon: const Icon(Icons.save_outlined),
            label: const Text('Save draft'),
            onPressed: _busy || _hasErrors ? null : () => _save(finalize: false),
          ),
          FilledButton.icon(
            icon: const Icon(Icons.lock_outline),
            label: const Text('Finalize'),
            onPressed: _busy || _hasErrors ? null : () => _save(finalize: true),
          ),
        ]),
      );

  Widget _summary(SalarySlip s) {
    final m = s.summary;
    Widget cell(String label, String v) => Expanded(
          child: Column(children: [
            Text(v, style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
            Text(label, style: Theme.of(context).textTheme.bodySmall, textAlign: TextAlign.center),
          ]),
        );
    return Card(
      margin: const EdgeInsets.all(8),
      color: Theme.of(context).colorScheme.secondaryContainer.withValues(alpha: 0.45),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 4),
        child: Column(children: [
          Text('Attendance this month', style: Theme.of(context).textTheme.titleSmall),
          const SizedBox(height: 8),
          Row(children: [
            cell('Days worked', '${m['days_worked']}'),
            cell('Shifts (8 h)', '${m['shifts']}'),
            cell('Total hours', cleanDecimal('${m['total_hours']}')),
          ]),
          const SizedBox(height: 8),
          Row(children: [
            cell('Overtime hours', cleanDecimal('${m['overtime_hours']}')),
            cell('Sundays worked', '${m['sundays_worked']}'),
            cell('Holidays worked', '${m['holidays_worked']}'),
          ]),
        ]),
      ),
    );
  }

  Widget _daily(SalarySlip s) {
    final t = DateFormat.jm();
    return Card(
      margin: const EdgeInsets.all(8),
      color: Theme.of(context).colorScheme.surfaceContainer,
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        title: Text('Daily breakdown (${s.days.length} days)'),
        subtitle: const Text('Shift = 8 h or more; under 8 h is paid as overtime'),
        children: [
          if (s.days.isEmpty)
            const Padding(padding: EdgeInsets.all(16), child: Text('No attendance this month.')),
          for (final d in s.days)
            ListTile(
              dense: true,
              leading: SizedBox(
                width: 44,
                child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                  Text(DateFormat.d().format(d.day),
                      style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
                  Text(DateFormat.E().format(d.day),
                      style: TextStyle(
                          fontSize: 11, color: d.isSunday ? Colors.red : null)),
                ]),
              ),
              title: Text('${d.firstIn != null ? t.format(d.firstIn!) : '-'} → '
                  '${d.lastOut != null ? t.format(d.lastOut!) : '—'}'
                  '${d.lastOut != null && d.firstIn != null && d.lastOut!.day != d.firstIn!.day ? ' (next day)' : ''}'),
              subtitle: Text([
                '${cleanDecimal(d.workedHours)} h',
                'shift ${d.shifts}',
                'OT ${cleanDecimal(d.overtimeHours)} h',
                if (d.isSunday) 'Sunday',
                if (d.isHoliday) d.holidayName.isEmpty ? 'Holiday' : d.holidayName,
              ].join(' · ')),
              trailing: d.missingOut
                  ? const Tooltip(
                      message: 'No clock-out: not counted',
                      child: Icon(Icons.warning_amber, color: Colors.orange))
                  : null,
            ),
        ],
      ),
    );
  }
}

class _RatesDialog extends StatefulWidget {
  const _RatesDialog(
      {required this.api, required this.userId, required this.config, required this.name});
  final ApiClient api;
  final int userId;
  final Map<String, dynamic> config;
  final String name;

  @override
  State<_RatesDialog> createState() => _RatesDialogState();
}

class _RatesDialogState extends State<_RatesDialog> {
  late final _wage = TextEditingController(text: cleanDecimal(widget.config['daily_wage']));
  late final _transport = TextEditingController(text: cleanDecimal(widget.config['transport']));
  late final _ot = TextEditingController(text: cleanDecimal(widget.config['ot_rate']));
  late final _sunday = TextEditingController(text: cleanDecimal(widget.config['sunday_rate']));
  late final _holiday = TextEditingController(text: cleanDecimal(widget.config['holiday_rate']));
  late bool _sunOk = widget.config['sunday_eligible'], _holOk = widget.config['holiday_eligible'];
  String? _error;
  bool _saving = false;

  Widget _field(TextEditingController c, String label, int places, num max) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: TextField(
          controller: c,
          onChanged: (_) => setState(() {}),
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.]'))],
          decoration: InputDecoration(
              labelText: label, prefixText: '₹ ', errorText: validate(c.text, places: places, max: max)),
        ),
      );

  bool get _valid => [
        validate(_wage.text, places: 3, max: _maxRate),
        validate(_transport.text, places: 2, max: _maxTransport),
        validate(_ot.text, places: 3, max: _maxRate),
        validate(_sunday.text, places: 3, max: _maxRate),
        validate(_holiday.text, places: 3, max: _maxRate),
      ].every((e) => e == null);

  Future<void> _save() async {
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.api.setSalaryConfig(widget.userId, {
        'daily_wage': _wage.text.trim(),
        'transport': _transport.text.trim(),
        'ot_rate': _ot.text.trim(),
        'sunday_rate': _sunday.text.trim(),
        'holiday_rate': _holiday.text.trim(),
        'sunday_eligible': _sunOk,
        'holiday_eligible': _holOk,
      });
      if (mounted) Navigator.pop(context, true);
    } on ApiException catch (e) {
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Rates · ${widget.name}'),
      content: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          _field(_wage, 'Daily wage (8 h shift)', 3, _maxRate),
          _field(_transport, 'Transport (per month)', 2, _maxTransport),
          _field(_ot, 'Overtime rate (per hour)', 3, _maxRate),
          _field(_sunday, 'Sunday rate', 3, _maxRate),
          _field(_holiday, 'National holiday rate', 3, _maxRate),
          SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Sunday pay applies'),
              value: _sunOk,
              onChanged: (v) => setState(() => _sunOk = v)),
          SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('National holiday pay applies'),
              value: _holOk,
              onChanged: (v) => setState(() => _holOk = v)),
          const Text('Only this employee changes. Finalized slips keep their old rates.',
              style: TextStyle(fontSize: 12)),
          if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
        ]),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
        FilledButton(
            onPressed: _saving || !_valid ? null : _save, child: const Text('Save rates')),
      ],
    );
  }
}
