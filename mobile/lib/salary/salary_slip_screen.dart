import 'dart:async';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

import '../api/api_client.dart';
import '../auth/two_factor.dart';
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
  late SalaryConfig _rates = widget.employee.config; // current rates (for editing)
  String? _loadError;
  bool _loading = true, _busy = false, _downloading = false;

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
    if (!mounted) return;
    setState(() => _busy = true);
    try {
      final r = await withTwoFactor(
        context,
        _api,
        (code) => finalize
            ? _api.finalizeSalary(s.userId, s.year, s.month, _overrides(), totp: code)
            : _api.saveSalaryDraft(s.userId, s.year, s.month, _overrides(), totp: code),
        purpose: finalize ? 'Finalize salary slip' : 'Save salary draft',
      );
      if (r == null || !mounted) return;
      _fill(r);
      if (finalize) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: const Text('Salary slip finalized'),
          action: SnackBarAction(label: 'Download', onPressed: () => _download()),
        ));
      } else {
        _snack('Draft saved');
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _serverError = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _snack(String m) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  /// Finalized slips only: the server builds the PDF from the frozen slip, so it shows
  /// exactly what was finalized. [share] sends it to WhatsApp / mail / Drive instead of
  /// saving it on the phone.
  Future<void> _download({bool share = false}) async {
    final s = _slip;
    if (s == null || !s.finalized || _downloading) return;
    setState(() => _downloading = true);
    try {
      final (name, bytes) = await _api.salarySlipPdf(s.userId, s.year, s.month);
      if (share) {
        final file = File('${(await getTemporaryDirectory()).path}/$name');
        await file.writeAsBytes(bytes);
        await SharePlus.instance.share(ShareParams(
          files: [XFile(file.path, mimeType: 'application/pdf')],
          subject: 'Salary slip ${s.name} ${DateFormat.yMMMM().format(_month)}',
        ));
        return;
      }
      // System "Save as" screen (Downloads by default on Android).
      final saved = await FilePicker.saveFile(
        fileName: name,
        bytes: bytes,
        mimeType: 'application/pdf',
        dialogTitle: 'Save salary slip',
      );
      if (saved != null && mounted) _snack('Saved $name');
    } on ApiException catch (e) {
      if (mounted) _snack(e.message);
    } catch (e) {
      if (mounted) _snack('Download failed: $e');
    } finally {
      if (mounted) setState(() => _downloading = false);
    }
  }

  /// Opens the employee's current rates (not the frozen ones of a finalized slip).
  Future<void> _editRates() async {
    final saved = await editRates(context,
        api: _api, userId: widget.employee.userId, name: widget.employee.name, current: _rates);
    if (saved != null) {
      _rates = saved;
      _snack('Rates saved for ${widget.employee.name}');
      _load();
    }
  }

  // ---------------------------------------------------------------- UI

  @override
  Widget build(BuildContext context) {
    final s = _slip;
    final tt = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(
        title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(widget.employee.name, overflow: TextOverflow.ellipsis),
          Text('${widget.employee.empCode} · Salary slip', style: tt.bodySmall),
        ]),
      ),
      bottomNavigationBar: s == null || _loading || _loadError != null
          ? null
          : s.finalized
              ? _downloadBar()
              : _actions(),
      body: Column(children: [
        _monthBar(),
        const Divider(height: 1),
        Expanded(
          child: _loading
              ? const Center(child: CircularProgressIndicator())
              : _loadError != null
                  ? Center(
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Text(_loadError!, textAlign: TextAlign.center),
                      TextButton(onPressed: _load, child: const Text('Retry')),
                    ]))
                  : RefreshIndicator(onRefresh: _load, child: _body(s!)),
        ),
      ]),
    );
  }

  Widget _monthBar() => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        child: Row(children: [
          IconButton(
              tooltip: 'Previous month',
              icon: const Icon(Icons.chevron_left),
              onPressed: () => _setMonth(DateTime(_month.year, _month.month - 1))),
          Expanded(
            child: TextButton.icon(
              icon: const Icon(Icons.calendar_month, size: 20),
              label: Text(DateFormat.yMMMM().format(_month),
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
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
          ),
          IconButton(
              tooltip: 'Next month',
              icon: const Icon(Icons.chevron_right),
              onPressed: !_month.isBefore(_thisMonth)
                  ? null
                  : () => _setMonth(DateTime(_month.year, _month.month + 1))),
        ]),
      );

  Widget _body(SalarySlip s) {
    final ro = s.finalized;
    return ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 24), children: [
      _netPay(s),
      if (s.warnings.isNotEmpty) ...[const SizedBox(height: 12), _warnings(s)],
      if (!ro && _savedEdits(s).isNotEmpty) ...[const SizedBox(height: 12), _editsBanner(s)],
      const SizedBox(height: 12),
      _ratesCard(s),
      const SizedBox(height: 12),
      _payslip(s, ro),
      if (_serverError != null)
        Padding(
          padding: const EdgeInsets.fromLTRB(4, 8, 4, 0),
          child: Text(_serverError!,
              style: TextStyle(color: Theme.of(context).colorScheme.error)),
        ),
      const SizedBox(height: 12),
      _summary(s),
      const SizedBox(height: 12),
      _daily(s),
    ]);
  }

  /// Section card: a title row, then the content.
  Widget _section(String title, Widget child, {Widget? trailing, IconData? icon}) {
    final cs = Theme.of(context).colorScheme;
    return Card(
      margin: EdgeInsets.zero,
      elevation: 0,
      color: cs.surfaceContainerLow,
      shape: RoundedRectangleBorder(
          side: BorderSide(color: cs.outlineVariant), borderRadius: BorderRadius.circular(16)),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            if (icon != null) ...[Icon(icon, size: 20, color: cs.primary), const SizedBox(width: 8)],
            Expanded(
                child: Text(title,
                    style: Theme.of(context)
                        .textTheme
                        .titleSmall
                        ?.copyWith(fontWeight: FontWeight.w700))),
            ?trailing,
          ]),
          const SizedBox(height: 10),
          child,
        ]),
      ),
    );
  }

  Widget _netPay(SalarySlip s) {
    final cs = Theme.of(context).colorScheme;
    final (icon, label) = switch (s.status) {
      'finalized' => (Icons.lock, 'Finalized'),
      'draft' => (Icons.edit_note, 'Draft saved'),
      _ => (Icons.pending_outlined, 'Not saved yet'),
    };
    final total = _totalPaise;
    final onC = cs.onPrimaryContainer;
    return Card(
      margin: EdgeInsets.zero,
      elevation: 0,
      color: cs.primaryContainer,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Text('NET PAY',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                      color: onC.withValues(alpha: 0.75),
                      letterSpacing: 1.5,
                      fontSize: 12,
                      fontWeight: FontWeight.w600)),
            ),
            if (_checking)
              Padding(
                padding: const EdgeInsets.only(right: 8),
                child: SizedBox.square(
                    dimension: 14, child: CircularProgressIndicator(strokeWidth: 2, color: onC)),
              ),
            Flexible(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                    color: cs.surface.withValues(alpha: 0.7),
                    borderRadius: BorderRadius.circular(20)),
                child: Row(mainAxisSize: MainAxisSize.min, children: [
                  Icon(icon, size: 14, color: cs.primary),
                  const SizedBox(width: 4),
                  Flexible(
                    child: Text(label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                            fontSize: 12, color: cs.primary, fontWeight: FontWeight.w600)),
                  ),
                ]),
              ),
            ),
          ]),
          const SizedBox(height: 8),
          FittedBox(
            fit: BoxFit.scaleDown,
            alignment: Alignment.centerLeft,
            child: Text(rupees(total),
                style: TextStyle(fontSize: 34, fontWeight: FontWeight.w700, color: onC)),
          ),
          const SizedBox(height: 4),
          Text(_hasErrors ? 'Fix the highlighted values' : amountInWords(total),
              style: TextStyle(
                  color: _hasErrors ? cs.error : onC.withValues(alpha: 0.8), fontSize: 13)),
          if (s.finalized && s.finalizedAt != null) ...[
            const SizedBox(height: 6),
            Text('Finalized on ${DateFormat.yMMMd().add_jm().format(s.finalizedAt!)}',
                style: TextStyle(color: onC.withValues(alpha: 0.7), fontSize: 12)),
          ],
        ]),
      ),
    );
  }

  Widget _warnings(SalarySlip s) {
    final cs = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
          color: cs.tertiaryContainer.withValues(alpha: 0.6),
          borderRadius: BorderRadius.circular(12)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        for (final w in s.warnings)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Icon(Icons.info_outline, size: 16, color: cs.onTertiaryContainer),
              const SizedBox(width: 8),
              Expanded(
                  child: Text(w,
                      style: TextStyle(fontSize: 13, color: cs.onTertiaryContainer))),
            ]),
          ),
      ]),
    );
  }

  /// Values typed in by hand and saved in the draft: "Basic Pay quantity: 1 (calculated 3)".
  /// They replace the attendance figures until reset, so say so plainly.
  List<String> _savedEdits(SalarySlip s) => [
        for (final l in s.lines)
          for (final f in l.edited)
            switch (f) {
              'quantity' => '${l.label} quantity: ${cleanDecimal(l.quantity)} '
                  '(calculated ${cleanDecimal(l.autoQuantity)})',
              'rate' => '${l.label} rate: ₹${cleanDecimal(l.rate)} '
                  '(calculated ₹${cleanDecimal(l.autoRate)})',
              _ => '${l.label}: ₹${cleanDecimal(l.amount)} '
                  '(calculated ₹${cleanDecimal(l.autoAmount)})',
            },
      ];

  Widget _editsBanner(SalarySlip s) {
    final cs = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
      decoration: BoxDecoration(
          color: Colors.deepOrange.withValues(alpha: 0.1),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: Colors.deepOrange.withValues(alpha: 0.4))),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          const Icon(Icons.edit_note, color: Colors.deepOrange, size: 20),
          const SizedBox(width: 8),
          Expanded(
            child: Text('This draft has values typed in by hand',
                style: TextStyle(fontWeight: FontWeight.w700, color: cs.onSurface)),
          ),
        ]),
        const SizedBox(height: 4),
        Text('They are used instead of the attendance figures:',
            style: TextStyle(fontSize: 13, color: cs.onSurfaceVariant)),
        for (final e in _savedEdits(s))
          Padding(
            padding: const EdgeInsets.only(top: 2, left: 8),
            child: Text('• $e', style: const TextStyle(fontSize: 13)),
          ),
        Align(
          alignment: Alignment.centerRight,
          child: TextButton(
            onPressed: _busy
                ? null
                : () {
                    _fill(_slip!, auto: true);
                    _changed('');
                    _snack('Calculated values restored. Save the draft to keep them.');
                  },
            child: const Text('Use calculated values'),
          ),
        ),
      ]),
    );
  }

  /// The rates this slip uses, with the shift length, and a way to change them.
  Widget _ratesCard(SalarySlip s) {
    final c = s.config;
    String money(String k) => '₹${cleanDecimal('${c[k]}')}';
    final items = <(String, String)>[
      ('Shift', '${_shiftHours(s)} h'),
      ('Daily wage', money('daily_wage')),
      ('Overtime', '${money('ot_rate')}/h'),
      ('Transport', '${money('transport')}/mo'),
      ('Sunday', c['sunday_eligible'] == true ? money('sunday_rate') : 'Not eligible'),
      ('Holiday', c['holiday_eligible'] == true ? money('holiday_rate') : 'Not eligible'),
    ];
    return _section(
      s.finalized ? 'Rates used on this slip' : 'Rates & shift',
      icon: Icons.tune,
      trailing: TextButton.icon(
        onPressed: _editRates,
        icon: const Icon(Icons.edit, size: 18),
        label: const Text('Edit'),
        style: TextButton.styleFrom(visualDensity: VisualDensity.compact),
      ),
      LayoutBuilder(builder: (context, box) {
        final cols = box.maxWidth > 480 ? 6 : 3;
        final w = (box.maxWidth - (cols - 1) * 8) / cols;
        return Wrap(spacing: 8, runSpacing: 8, children: [
          for (final (k, v) in items) SizedBox(width: w, child: _stat(k, v, small: true)),
        ]);
      }),
    );
  }

  Widget _stat(String label, String value, {bool small = false}) {
    final cs = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 10),
      decoration: BoxDecoration(
          color: cs.surfaceContainerHighest.withValues(alpha: 0.6),
          borderRadius: BorderRadius.circular(10)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 11, color: cs.onSurfaceVariant)),
        const SizedBox(height: 2),
        Text(value,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: small ? 14 : 18, fontWeight: FontWeight.w700)),
      ]),
    );
  }

  Widget _payslip(SalarySlip s, bool ro) {
    final cs = Theme.of(context).colorScheme;
    final head = TextStyle(
        fontWeight: FontWeight.w600, fontSize: 12, color: cs.onSurfaceVariant, letterSpacing: 0.3);
    final total = _totalPaise;
    final line = BorderSide(color: cs.outlineVariant.withValues(alpha: 0.7));
    return _section(
      'Earnings',
      icon: Icons.receipt_long,
      trailing: Text(DateFormat('dd MMM yyyy').format(s.slipDate),
          style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant)),
      Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (!ro)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text('Values are calculated from attendance. Change any box to adjust; '
                'changed values are shown in orange.',
                style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant)),
          ),
        Table(
          border: TableBorder(horizontalInside: line, bottom: line),
          columnWidths: const {
            0: FlexColumnWidth(2.3),
            1: FlexColumnWidth(1.5),
            2: FlexColumnWidth(1.6),
            3: FlexColumnWidth(1.9),
          },
          defaultVerticalAlignment: TableCellVerticalAlignment.middle,
          children: [
            TableRow(children: [
              _cell(Text('Item', style: head)),
              _cell(Text('Qty', style: head, textAlign: TextAlign.center)),
              _cell(Text('Rate ₹', style: head, textAlign: TextAlign.center)),
              _cell(Text('Amount ₹', style: head, textAlign: TextAlign.right)),
            ]),
            _qtyRow(s, 'days', ro),
            TableRow(children: [
              _cell(Text(s.line('transport').label)),
              _cell(const Text('—', textAlign: TextAlign.center)),
              _cell(const Text('—', textAlign: TextAlign.center)),
              _cell(ro
                  ? Text(paiseToString(_linePaise('transport')), textAlign: TextAlign.right)
                  : _input(_transport, _transportError, edited: _isEdited('transport', 'amount'))),
            ]),
            _qtyRow(s, 'holidays', ro || !(s.config['holiday_eligible'] as bool)),
            _qtyRow(s, 'sundays', ro || !(s.config['sunday_eligible'] as bool)),
            _qtyRow(s, 'overtime', ro),
          ],
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(6, 12, 6, 0),
          child: Row(children: [
            const Text('Total', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
            const SizedBox(width: 12),
            Expanded(
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerRight,
                child: Text(rupees(total),
                    style:
                        TextStyle(fontWeight: FontWeight.w700, fontSize: 17, color: cs.primary)),
              ),
            ),
          ]),
        ),
      ]),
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

  static const _lineHints = {
    'days': 'full shifts × wage per shift',
    'holidays': 'days worked × rate',
    'sundays': 'days worked × rate',
    'overtime': 'hours × rate per hour',
  };

  TableRow _qtyRow(SalarySlip s, String k, bool ro) => TableRow(children: [
        _cell(Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(s.line(k).label),
          if (_lineHints[k] != null)
            Text(_lineHints[k]!,
                style: TextStyle(
                    fontSize: 11, color: Theme.of(context).colorScheme.onSurfaceVariant)),
        ])),
        _cell(ro
            ? Text(_qty[k]!.text, textAlign: TextAlign.center)
            : _input(_qty[k]!, _qtyError(k), edited: _isEdited(k, 'quantity'))),
        _cell(ro
            ? Text(_rate[k]!.text, textAlign: TextAlign.center)
            : _input(_rate[k]!, _rateError(k), edited: _isEdited(k, 'rate'))),
        _cell(Text(paiseToString(_linePaise(k)),
            textAlign: TextAlign.right, style: const TextStyle(fontWeight: FontWeight.w600))),
      ]);

  Widget _cell(Widget child) =>
      Padding(padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8), child: child);

  Widget _input(TextEditingController c, String? error, {required bool edited}) {
    final cs = Theme.of(context).colorScheme;
    OutlineInputBorder border(Color color) => OutlineInputBorder(
        borderRadius: BorderRadius.circular(8), borderSide: BorderSide(color: color));
    return TextField(
      controller: c,
      onChanged: _changed,
      textAlign: TextAlign.center,
      keyboardType: const TextInputType.numberWithOptions(decimal: true),
      inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.]'))],
      style: TextStyle(
          fontSize: 14,
          color: edited ? Colors.deepOrange : null,
          fontWeight: edited ? FontWeight.w700 : null),
      decoration: InputDecoration(
        isDense: true,
        filled: true,
        fillColor: edited ? Colors.deepOrange.withValues(alpha: 0.08) : cs.surface,
        contentPadding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
        border: border(cs.outlineVariant),
        enabledBorder: border(edited ? Colors.deepOrange : cs.outlineVariant),
        errorText: error,
        errorMaxLines: 2,
        errorStyle: const TextStyle(fontSize: 10),
      ),
    );
  }

  /// Fixed bar at the bottom: reset, save draft, finalize.
  Widget _actions() {
    final cs = Theme.of(context).colorScheme;
    return Material(
      color: cs.surfaceContainer,
      elevation: 3,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
          child: Row(children: [
            IconButton(
              tooltip: 'Reset to calculated values',
              icon: const Icon(Icons.restart_alt),
              onPressed: _busy || !_edited && !_hasErrors
                  ? null
                  : () {
                      _fill(_slip!, auto: true);
                      _changed('');
                    },
            ),
            const SizedBox(width: 4),
            Expanded(
              child: OutlinedButton(
                onPressed: _busy || _hasErrors ? null : () => _save(finalize: false),
                child: const Text('Save draft'),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: FilledButton.icon(
                icon: const Icon(Icons.lock_outline, size: 18),
                label: const Text('Finalize'),
                onPressed: _busy || _hasErrors ? null : () => _save(finalize: true),
              ),
            ),
          ]),
        ),
      ),
    );
  }

  /// Fixed bar at the bottom of a finalized slip: download (save) or share the PDF.
  Widget _downloadBar() {
    final cs = Theme.of(context).colorScheme;
    return Material(
      color: cs.surfaceContainer,
      elevation: 3,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
          child: Row(children: [
            Expanded(
              child: FilledButton.icon(
                icon: _downloading
                    ? const SizedBox.square(
                        dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.download, size: 20),
                label: const Text('Download payslip'),
                onPressed: _downloading ? null : () => _download(),
              ),
            ),
            const SizedBox(width: 8),
            OutlinedButton.icon(
              icon: const Icon(Icons.share, size: 18),
              label: const Text('Share'),
              onPressed: _downloading ? null : () => _download(share: true),
            ),
          ]),
        ),
      ),
    );
  }

  /// The shift length this slip was calculated with (old slips: 8 h).
  String _shiftHours(SalarySlip s) => cleanDecimal('${s.config['shift_hours'] ?? '8'}');

  Widget _summary(SalarySlip s) {
    final m = s.summary;
    final items = <(String, String)>[
      ('Days worked', '${m['days_worked']}'),
      ('Shifts (${_shiftHours(s)} h)', '${m['shifts']}'),
      ('Total hours', cleanDecimal('${m['total_hours']}')),
      ('Overtime hours', cleanDecimal('${m['overtime_hours']}')),
      ('Sundays worked', '${m['sundays_worked']}'),
      ('Holidays worked', '${m['holidays_worked']}'),
    ];
    return _section(
      'Attendance',
      icon: Icons.event_available,
      LayoutBuilder(builder: (context, box) {
        final cols = box.maxWidth > 480 ? 6 : 3;
        final w = (box.maxWidth - (cols - 1) * 8) / cols;
        return Wrap(spacing: 8, runSpacing: 8, children: [
          for (final (k, v) in items) SizedBox(width: w, child: _stat(k, v)),
        ]);
      }),
    );
  }

  Widget _daily(SalarySlip s) {
    final t = DateFormat.jm();
    final cs = Theme.of(context).colorScheme;
    return Card(
      margin: EdgeInsets.zero,
      elevation: 0,
      color: cs.surfaceContainerLow,
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(
          side: BorderSide(color: cs.outlineVariant), borderRadius: BorderRadius.circular(16)),
      child: ExpansionTile(
        shape: const Border(),
        leading: Icon(Icons.view_list, color: cs.primary),
        title: Text('Daily breakdown (${s.days.length} days)',
            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14)),
        subtitle: Text('${_shiftHours(s)} h or more is one shift; a shorter day is paid '
            'as overtime', style: const TextStyle(fontSize: 12)),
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
                      style: TextStyle(fontSize: 11, color: d.isSunday ? cs.error : null)),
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

/// Opens [RatesScreen]. Returns the saved rates, or null if nothing was saved.
Future<SalaryConfig?> editRates(BuildContext context,
        {required ApiClient api, required int userId, required String name, SalaryConfig? current}) =>
    Navigator.of(context).push<SalaryConfig>(MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => RatesScreen(api: api, userId: userId, name: name, current: current)));

/// Edit one employee's shift and salary rates, or (with [current] null) put them on the
/// payroll. Saving asks for a Google Authenticator code. Pops the saved rates.
class RatesScreen extends StatefulWidget {
  const RatesScreen(
      {super.key, required this.api, required this.userId, this.current, required this.name});
  final ApiClient api;
  final int userId;
  final SalaryConfig? current; // null: new on the payroll
  final String name;

  @override
  State<RatesScreen> createState() => _RatesScreenState();
}

class _RatesScreenState extends State<RatesScreen> {
  // Defaults for someone new on the payroll: 8 h shift, Sunday / holiday pay ₹200.
  late final SalaryConfig? _c = widget.current;
  late final _shift = TextEditingController(text: cleanDecimal(_c?.shiftHours ?? '8'));
  late final _wage = TextEditingController(text: cleanDecimal(_c?.dailyWage ?? ''));
  late final _ot = TextEditingController(text: cleanDecimal(_c?.otRate ?? ''));
  late final _transport = TextEditingController(text: cleanDecimal(_c?.transport ?? '0'));
  late final _sunday = TextEditingController(text: cleanDecimal(_c?.sundayRate ?? '200'));
  late final _holiday = TextEditingController(text: cleanDecimal(_c?.holidayRate ?? '200'));
  late bool _sunOk = _c?.sundayEligible ?? true, _holOk = _c?.holidayEligible ?? true;
  String? _error;
  bool _saving = false;

  bool get _isNew => widget.current == null;

  @override
  void dispose() {
    for (final c in [_shift, _wage, _ot, _transport, _sunday, _holiday]) {
      c.dispose();
    }
    super.dispose();
  }

  // A shift is 1 to 24 hours.
  String? get _shiftError {
    final e = validate(_shift.text, places: 2, max: 24);
    if (e != null) return e;
    return parseScaled(_shift.text, 2)! < 100 ? 'At least 1' : null;
  }

  String? _err(TextEditingController c, int places, num max) =>
      validate(c.text, places: places, max: max);

  bool get _valid => [
        _shiftError,
        _err(_wage, 3, _maxRate),
        _err(_ot, 3, _maxRate),
        _err(_transport, 2, _maxTransport),
        _err(_sunday, 3, _maxRate),
        _err(_holiday, 3, _maxRate),
      ].every((e) => e == null);

  /// Hourly value of the daily wage, as a hint for choosing the OT rate.
  String? get _perHour {
    final w = parseScaled(_wage.text, 3), h = parseScaled(_shift.text, 2);
    if (w == null || h == null || h == 0 || _shiftError != null) return null;
    return rupees((w * 100 / h / 10).round());
  }

  Future<void> _save() async {
    FocusScope.of(context).unfocus();
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final saved = await withTwoFactor(
        context,
        widget.api,
        (code) => widget.api.setSalaryConfig(
            widget.userId,
            {
              'shift_hours': _shift.text.trim(),
              'daily_wage': _wage.text.trim(),
              'ot_rate': _ot.text.trim(),
              'transport': _transport.text.trim(),
              'sunday_rate': _sunday.text.trim(),
              'holiday_rate': _holiday.text.trim(),
              'sunday_eligible': _sunOk,
              'holiday_eligible': _holOk,
            },
            totp: code),
        purpose: _isNew ? 'Add ${widget.name} to payroll' : 'Change salary rates',
      );
      if (saved != null && mounted) Navigator.pop(context, saved);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Widget _field(TextEditingController c, String label,
          {String? error, String prefix = '₹ ', String? suffix, String? helper, bool enabled = true}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: TextField(
          controller: c,
          enabled: enabled,
          onChanged: (_) => setState(() {}),
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.]'))],
          decoration: InputDecoration(
            labelText: label,
            border: const OutlineInputBorder(),
            prefixText: prefix.isEmpty ? null : prefix,
            suffixText: suffix,
            helperText: helper,
            errorText: enabled ? error : null,
          ),
        ),
      );

  Widget _heading(String text, IconData icon) => Padding(
        padding: const EdgeInsets.fromLTRB(0, 8, 0, 12),
        child: Row(children: [
          Icon(icon, size: 20, color: Theme.of(context).colorScheme.primary),
          const SizedBox(width: 8),
          Expanded(
            child: Text(text,
                style:
                    Theme.of(context).textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
          ),
        ]),
      );

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final shiftLabel = _shiftError == null ? cleanDecimal(_shift.text) : '–';
    return Scaffold(
      appBar: AppBar(
        title: Text(_isNew ? 'Add to payroll' : 'Rates & shift'),
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(20),
          child: Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(widget.name, style: Theme.of(context).textTheme.bodyMedium),
          ),
        ),
      ),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
          child: FilledButton.icon(
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
            icon: _saving
                ? const SizedBox.square(
                    dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.verified_user_outlined),
            label: Text(_isNew ? 'Add to payroll' : 'Save changes'),
            onPressed: _saving || !_valid ? null : _save,
          ),
        ),
      ),
      body: ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 16), children: [
        _heading('Work shift', Icons.schedule),
        _field(_shift, 'Shift length', prefix: '', suffix: 'hours', error: _shiftError,
            helper: 'A day with at least this many hours counts as one shift. '
                'Extra hours, or a shorter day, are paid as overtime.'),
        _heading('Pay', Icons.payments_outlined),
        _field(_wage, 'Daily wage (per $shiftLabel h shift)',
            error: _err(_wage, 3, _maxRate),
            helper: _perHour == null ? null : 'About $_perHour per hour'),
        _field(_ot, 'Overtime rate', suffix: 'per hour', error: _err(_ot, 3, _maxRate)),
        _field(_transport, 'Transport allowance', suffix: 'per month',
            error: _err(_transport, 2, _maxTransport)),
        _heading('Sunday & holiday pay', Icons.event),
        SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Extra pay for working on Sunday'),
            value: _sunOk,
            onChanged: (v) => setState(() => _sunOk = v)),
        _field(_sunday, 'Sunday rate', suffix: 'per day', enabled: _sunOk,
            error: _err(_sunday, 3, _maxRate)),
        SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Extra pay for working on a national holiday'),
            value: _holOk,
            onChanged: (v) => setState(() => _holOk = v)),
        _field(_holiday, 'National holiday rate', suffix: 'per day', enabled: _holOk,
            error: _err(_holiday, 3, _maxRate)),
        const SizedBox(height: 4),
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Icon(Icons.info_outline, size: 16, color: cs.onSurfaceVariant),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
                'Only ${widget.name} changes. Finalized slips keep the rates they were made '
                'with. Saving asks for a Google Authenticator code.',
                style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant)),
          ),
        ]),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(_error!, style: TextStyle(color: cs.error)),
          ),
      ]),
    );
  }
}
