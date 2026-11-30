/// Salary arithmetic done exactly like the server: quantities have up to 2 decimals,
/// rates up to 3, amounts are rounded half-up to the paisa. Integers only (no floating
/// point), so the app and the server always agree to the paisa.
library;

final _number = RegExp(r'^\d+(\.\d+)?$');

/// Parse a non-negative decimal with at most [places] decimals into an integer scaled
/// by 10^places ("45.875", 3 -> 45875). Returns null if invalid.
int? parseScaled(String raw, int places) {
  final s = raw.trim();
  if (!_number.hasMatch(s)) return null;
  final parts = s.split('.');
  final frac = parts.length > 1 ? parts[1] : '';
  if (frac.length > places) return null;
  return int.parse(parts[0] + frac.padRight(places, '0'));
}

/// Error text for a field, or null when valid.
String? validate(String raw, {required int places, required num max}) {
  if (raw.trim().isEmpty) return 'Required';
  if (!_number.hasMatch(raw.trim())) return 'Numbers only';
  final v = parseScaled(raw, places);
  if (v == null) return 'Max $places decimals';
  if (v > max * _pow10(places)) return 'Max $max';
  return null;
}

int _pow10(int n) => [1, 10, 100, 1000][n];

/// quantity (2 dp) x rate (3 dp) -> paise, rounded half-up.
int amountPaise(int qtyHundredths, int rateThousandths) =>
    (qtyHundredths * rateThousandths + 500) ~/ 1000;

/// 743188 -> "7431.88"
String paiseToString(int paise) =>
    '${paise ~/ 100}.${(paise % 100).toString().padLeft(2, '0')}';

/// 743188 -> "₹7,431.88" (Indian grouping: 12,34,567.00)
String rupees(int paise) {
  final whole = (paise ~/ 100).toString();
  final frac = (paise % 100).toString().padLeft(2, '0');
  String grouped;
  if (whole.length <= 3) {
    grouped = whole;
  } else {
    final last3 = whole.substring(whole.length - 3);
    var rest = whole.substring(0, whole.length - 3);
    final groups = <String>[];
    while (rest.length > 2) {
      groups.insert(0, rest.substring(rest.length - 2));
      rest = rest.substring(0, rest.length - 2);
    }
    if (rest.isNotEmpty) groups.insert(0, rest);
    grouped = '${groups.join(',')},$last3';
  }
  return '₹$grouped.$frac';
}

/// Same scaled value rendered without trailing zeros: 4150000 (3dp) -> "4150"
String trimScaled(int value, int places) {
  final p = _pow10(places);
  final whole = value ~/ p;
  var frac = (value % p).toString().padLeft(places, '0').replaceAll(RegExp(r'0+$'), '');
  return frac.isEmpty ? '$whole' : '$whole.$frac';
}

/// Normalise a server decimal string for an input box: "830.000" -> "830".
String cleanDecimal(String? s) {
  if (s == null) return '';
  if (!s.contains('.')) return s;
  final t = s.replaceAll(RegExp(r'0+$'), '');
  return t.endsWith('.') ? t.substring(0, t.length - 1) : t;
}

const _ones = [
  '', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten',
  'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen',
  'Eighteen', 'Nineteen'
];
const _tens = [
  '', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety'
];

String _below100(int n) {
  if (n < 20) return _ones[n];
  return '${_tens[n ~/ 10]}${n % 10 != 0 ? ' ${_ones[n % 10]}' : ''}';
}

String _below1000(int n) {
  final parts = <String>[];
  if (n >= 100) parts.add('${_ones[n ~/ 100]} Hundred');
  if (n % 100 != 0) parts.add(_below100(n % 100));
  return parts.join(' ');
}

String _indian(int n) {
  if (n == 0) return 'Zero';
  final parts = <String>[];
  final crore = n ~/ 10000000;
  n %= 10000000;
  final lakh = n ~/ 100000;
  n %= 100000;
  final thousand = n ~/ 1000;
  n %= 1000;
  if (crore > 0) parts.add('${_indian(crore)} Crore');
  if (lakh > 0) parts.add('${_below100(lakh)} Lakh');
  if (thousand > 0) parts.add('${_below100(thousand)} Thousand');
  if (n > 0) parts.add(_below1000(n));
  return parts.join(' ');
}

/// 743188 -> "Rupees Seven Thousand Four Hundred Thirty One and Eighty Eight Paise Only"
String amountInWords(int paise) {
  final rupeesPart = paise ~/ 100, p = paise % 100;
  var w = 'Rupees ${_indian(rupeesPart)}';
  if (p > 0) w += ' and ${_below100(p)} Paise';
  return '$w Only';
}
