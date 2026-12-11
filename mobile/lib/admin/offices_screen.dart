import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:geolocator/geolocator.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api/api_client.dart';
import '../api/models.dart';

/// Reads the phone's position: (lat, lng, accuracy in metres). Throws a message.
typedef Locator = Future<(double, double, double)> Function();

Future<(double, double, double)> _locate() async {
  if (!await Geolocator.isLocationServiceEnabled()) {
    throw 'Location is off. Turn on location (GPS) and try again.';
  }
  var p = await Geolocator.checkPermission();
  if (p == LocationPermission.denied) p = await Geolocator.requestPermission();
  if (p == LocationPermission.denied || p == LocationPermission.deniedForever) {
    throw 'Allow location for SAT Clock-in in the phone settings.';
  }
  final pos = await Geolocator.getCurrentPosition(
      locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.best, timeLimit: Duration(seconds: 20)));
  return (pos.latitude, pos.longitude, pos.accuracy);
}

String _distance(int m) => m >= 1000 ? '${(m / 1000).toStringAsFixed(1)} km' : '$m m';

/// Admin → Offices: where staff may clock in from, and the blink/smile setting.
class OfficesScreen extends StatefulWidget {
  const OfficesScreen(
      {super.key, required this.api, this.locate = _locate, this.actions = const []});
  final ApiClient api;
  final Locator locate;

  /// App bar actions (the admin menu).
  final List<Widget> actions;

  @override
  State<OfficesScreen> createState() => _OfficesScreenState();
}

class _OfficesScreenState extends State<OfficesScreen> {
  late Future<(ClockSettings, List<Office>)> _data;

  @override
  void initState() {
    super.initState();
    _data = _fetch(); // no setState inside initState
  }

  Future<(ClockSettings, List<Office>)> _fetch() async =>
      (await widget.api.clockSettings(), await widget.api.offices());

  Future<void> _load() async {
    final f = _fetch();
    setState(() {
      _data = f;
    });
    await f;
  }

  void _snack(String msg) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));

  Future<void> _setLiveness(bool on) async {
    try {
      await widget.api.setLivenessRequired(on);
      _snack(on ? 'Staff will be asked to blink or smile' : 'Staff just look at the camera');
      await _load();
    } on ApiException catch (e) {
      _snack(e.message);
    }
  }

  Future<void> _edit([Office? office]) async {
    final changed = await Navigator.of(context).push<bool>(MaterialPageRoute(
        builder: (_) => OfficeEditScreen(api: widget.api, office: office, locate: widget.locate)));
    if (changed == true) await _load();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Offices'), actions: widget.actions),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _edit(),
        icon: const Icon(Icons.add_location_alt),
        label: const Text('Add office'),
      ),
      body: FutureBuilder(
        future: _data,
        builder: (context, snap) {
          if (snap.hasError) {
            return Center(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Text('${snap.error}', textAlign: TextAlign.center),
                TextButton(onPressed: _load, child: const Text('Retry')),
              ]),
            );
          }
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final (settings, offices) = snap.data!;
          return RefreshIndicator(
            onRefresh: _load,
            child: ListView(padding: const EdgeInsets.only(bottom: 88), children: [
              _rulesCard(settings),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
                child: Text('Offices', style: Theme.of(context).textTheme.titleMedium),
              ),
              if (offices.isEmpty)
                const Padding(
                  padding: EdgeInsets.fromLTRB(16, 4, 16, 16),
                  child: Text('No office yet: staff can clock in from anywhere. Add an office '
                      'to allow clock-in only near it.'),
                ),
              for (final o in offices) _tile(o),
            ]),
          );
        },
      ),
    );
  }

  Widget _rulesCard(ClockSettings s) {
    final cs = Theme.of(context).colorScheme;
    final fenced = s.activeOffices > 0;
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 12, 12, 0),
      child: Column(children: [
        SwitchListTile(
          secondary: const Icon(Icons.sentiment_satisfied_alt),
          title: const Text('Blink or smile check'),
          subtitle: Text(s.livenessRequired
              ? 'On: staff blink or smile on camera. Stops someone holding up a photo.'
              : 'Off: staff just look at the camera. Faster, but a photo held up to '
                  'the camera could pass.'),
          value: s.livenessRequired,
          onChanged: _setLiveness,
        ),
        const Divider(height: 1),
        ListTile(
          leading: Icon(fenced ? Icons.location_on : Icons.location_off,
              color: fenced ? Colors.green : cs.onSurfaceVariant),
          title: const Text('Location check'),
          subtitle: Text(fenced
              ? 'On: clock-in only within an office\'s radius '
                  '(${s.activeOffices} office${s.activeOffices == 1 ? '' : 's'}).'
              : 'Off: no active office, clock-in works anywhere.'),
        ),
      ]),
    );
  }

  Widget _tile(Office o) => ListTile(
        leading: Icon(Icons.apartment, color: o.active ? Colors.indigo : Colors.grey),
        title: Text(o.name, overflow: TextOverflow.ellipsis),
        subtitle: Text(
          '${o.active ? 'Within ${_distance(o.radiusM)}' : 'Not in use'} · '
          '${o.lat.toStringAsFixed(5)}, ${o.lng.toStringAsFixed(5)}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        trailing: const Icon(Icons.chevron_right),
        onTap: () => _edit(o),
      );
}

/// Add or edit one office. Pops true when saved or deleted.
class OfficeEditScreen extends StatefulWidget {
  const OfficeEditScreen({super.key, required this.api, this.office, this.locate = _locate});
  final ApiClient api;
  final Office? office;
  final Locator locate;

  @override
  State<OfficeEditScreen> createState() => _OfficeEditScreenState();
}

class _OfficeEditScreenState extends State<OfficeEditScreen> {
  static const minRadius = 20, maxRadius = 5000;
  late final _name = TextEditingController(text: widget.office?.name ?? '');
  late final _lat = TextEditingController(text: widget.office?.lat.toString() ?? '');
  late final _lng = TextEditingController(text: widget.office?.lng.toString() ?? '');
  late final _radius = TextEditingController(text: '${widget.office?.radiusM ?? 100}');
  late bool _active = widget.office?.active ?? true;
  bool _locating = false, _saving = false, _tried = false;
  String? _locNote;

  @override
  void dispose() {
    for (final c in [_name, _lat, _lng, _radius]) {
      c.dispose();
    }
    super.dispose();
  }

  double? get _latV => double.tryParse(_lat.text.trim());
  double? get _lngV => double.tryParse(_lng.text.trim());
  int? get _radiusV => int.tryParse(_radius.text.trim());

  String? get _nameError => _name.text.trim().isEmpty ? 'Enter a name' : null;
  String? get _latError {
    final v = _latV;
    return v == null || v < -90 || v > 90 ? 'Latitude: a number from -90 to 90' : null;
  }

  String? get _lngError {
    final v = _lngV;
    return v == null || v < -180 || v > 180 ? 'Longitude: a number from -180 to 180' : null;
  }

  String? get _radiusError {
    final v = _radiusV;
    return v == null || v < minRadius || v > maxRadius
        ? 'From $minRadius to $maxRadius metres'
        : null;
  }

  bool get _valid =>
      _nameError == null && _latError == null && _lngError == null && _radiusError == null;

  /// "11.0168, 76.9558" pasted (from Google Maps) into either box: split it.
  void _maybeSplit(String v) {
    final m = RegExp(r'^\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*$').firstMatch(v);
    if (m != null) {
      _lat.text = m.group(1)!;
      _lng.text = m.group(2)!;
    }
    setState(() {});
  }

  Future<void> _useHere() async {
    setState(() {
      _locating = true;
      _locNote = null;
    });
    try {
      final (lat, lng, acc) = await widget.locate();
      setState(() {
        _lat.text = lat.toStringAsFixed(6);
        _lng.text = lng.toStringAsFixed(6);
        _locNote = 'Location from this phone (accurate to about ${acc.round()} m). '
            'Stand inside the office when you do this.';
      });
    } catch (e) {
      setState(() => _locNote = e is String ? e : 'Could not get the location. Try again.');
    } finally {
      if (mounted) setState(() => _locating = false);
    }
  }

  Future<void> _openMap() async {
    if (_latError != null || _lngError != null) return;
    await launchUrl(
        Uri.parse('https://www.google.com/maps/search/?api=1&query=${_latV!},${_lngV!}'),
        mode: LaunchMode.externalApplication);
  }

  Future<void> _save() async {
    setState(() => _tried = true);
    if (!_valid) return;
    setState(() => _saving = true);
    try {
      await widget.api.saveOffice(Office(
          id: widget.office?.id,
          name: _name.text.trim(),
          lat: _latV!,
          lng: _lngV!,
          radiusM: _radiusV!,
          active: _active));
      if (mounted) Navigator.pop(context, true);
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _delete() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Delete ${widget.office!.name}?'),
        content: const Text('Staff can no longer clock in from here. If it is the last '
            'office, clock-in works from anywhere again.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(
              style: FilledButton.styleFrom(backgroundColor: Colors.red),
              onPressed: () => Navigator.pop(c, true),
              child: const Text('Delete')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await widget.api.deleteOffice(widget.office!.id!);
      if (mounted) Navigator.pop(context, true);
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final radius = (_radiusV ?? 100).clamp(minRadius, 1000).toDouble();
    final coord = [FilteringTextInputFormatter.allow(RegExp(r'[-0-9., ]'))];
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.office == null ? 'Add office' : 'Edit office'),
        actions: [
          if (widget.office != null)
            IconButton(
                tooltip: 'Delete office', icon: const Icon(Icons.delete), onPressed: _delete),
        ],
      ),
      body: ListView(padding: const EdgeInsets.fromLTRB(16, 12, 16, 24), children: [
        TextField(
          controller: _name,
          onChanged: (_) => setState(() {}),
          textCapitalization: TextCapitalization.words,
          decoration: InputDecoration(
              labelText: 'Office name',
              hintText: 'e.g. Main office',
              errorText: _tried ? _nameError : null),
        ),
        const SizedBox(height: 20),
        Text('Location', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 8),
        FilledButton.tonalIcon(
          icon: _locating
              ? const SizedBox.square(
                  dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.my_location),
          label: const Text('Use my current location'),
          onPressed: _locating ? null : _useHere,
        ),
        if (_locNote != null)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(_locNote!, style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant)),
          ),
        const SizedBox(height: 12),
        Text('Or type it (in Google Maps, long-press the spot and copy the numbers):',
            style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant)),
        const SizedBox(height: 8),
        TextField(
          controller: _lat,
          onChanged: _maybeSplit,
          inputFormatters: coord,
          keyboardType: const TextInputType.numberWithOptions(signed: true, decimal: true),
          decoration: InputDecoration(
              labelText: 'Latitude',
              hintText: 'e.g. 11.016844',
              errorText: _tried ? _latError : null),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _lng,
          onChanged: _maybeSplit,
          inputFormatters: coord,
          keyboardType: const TextInputType.numberWithOptions(signed: true, decimal: true),
          decoration: InputDecoration(
              labelText: 'Longitude',
              hintText: 'e.g. 76.955832',
              errorText: _tried ? _lngError : null),
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            icon: const Icon(Icons.map),
            label: const Text('Check on Google Maps'),
            onPressed: _latError == null && _lngError == null ? _openMap : null,
          ),
        ),
        const SizedBox(height: 12),
        Text('Allowed distance (radius)', style: Theme.of(context).textTheme.titleSmall),
        Text('Staff can clock in within this many metres of the point. GPS indoors is often '
            'off by 20-50 m, so 100 m or more works best.',
            style: TextStyle(fontSize: 12, color: cs.onSurfaceVariant)),
        Slider(
          value: radius,
          min: minRadius.toDouble(),
          max: 1000,
          divisions: 98,
          label: '${radius.round()} m',
          onChanged: (v) => setState(() => _radius.text = '${(v / 10).round() * 10}'),
        ),
        TextField(
          controller: _radius,
          onChanged: (_) => setState(() {}),
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
          keyboardType: TextInputType.number,
          decoration: InputDecoration(
              labelText: 'Radius',
              suffixText: 'metres',
              errorText: _tried ? _radiusError : null),
        ),
        const SizedBox(height: 8),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('In use'),
          subtitle: const Text('Off: staff can\'t clock in here (the office is kept).'),
          value: _active,
          onChanged: (v) => setState(() => _active = v),
        ),
      ]),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
          child: FilledButton(
            onPressed: _saving ? null : _save,
            child: Text(widget.office == null ? 'Add office' : 'Save'),
          ),
        ),
      ),
    );
  }
}
