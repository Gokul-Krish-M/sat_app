import 'package:attendance_app/salary/salary_math.dart';
import 'package:flutter_test/flutter_test.dart';

/// Same cases as backend/tests/test_salary.py: the app and the server must agree.
void main() {
  test('parse and validate', () {
    expect(parseScaled('45.875', 3), 45875);
    expect(parseScaled('830', 3), 830000);
    expect(parseScaled('8.5', 2), 850);
    expect(parseScaled('1.234', 2), isNull); // too many decimals
    expect(parseScaled('-1', 2), isNull);
    expect(parseScaled('abc', 2), isNull);
    expect(parseScaled('1e3', 2), isNull);
    expect(validate('32', places: 2, max: 31), 'Max 31');
    expect(validate('', places: 2, max: 31), 'Required');
    expect(validate('31', places: 2, max: 31), isNull);
  });

  test('amounts round half-up to the paisa', () {
    expect(amountPaise(parseScaled('3', 2)!, parseScaled('45.875', 3)!), 13763); // 137.625
    expect(amountPaise(parseScaled('8.5', 2)!, parseScaled('103.75', 3)!), 88188); // 881.875
    expect(amountPaise(parseScaled('5', 2)!, parseScaled('830', 3)!), 415000);
    expect(paiseToString(743188), '7431.88');
    expect(paiseToString(5), '0.05');
  });

  test('the January example from the backend tests totals 7431.88', () {
    final total = amountPaise(500, 830000) + // 5 shifts x 830
        200000 + // transport
        amountPaise(100, 200000) + // 1 holiday
        amountPaise(100, 200000) + // 1 Sunday
        amountPaise(850, 103750); // 8.5 OT h x 103.75
    expect(total, 743188);
  });

  test('Indian currency format', () {
    expect(rupees(743188), '₹7,431.88');
    expect(rupees(12345678900), '₹12,34,56,789.00');
    expect(rupees(99900), '₹999.00');
  });

  test('amount in words matches the server', () {
    const cases = {
      0: 'Rupees Zero Only',
      100: 'Rupees One Only',
      1500: 'Rupees Fifteen Only',
      200000: 'Rupees Two Thousand Only',
      743188: 'Rupees Seven Thousand Four Hundred Thirty One and Eighty Eight Paise Only',
      2159050: 'Rupees Twenty One Thousand Five Hundred Ninety and Fifty Paise Only',
      10000000: 'Rupees One Lakh Only',
      23456705: 'Rupees Two Lakh Thirty Four Thousand Five Hundred Sixty Seven and Five Paise Only',
      1234567800:
          'Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight Only',
    };
    cases.forEach((paise, words) => expect(amountInWords(paise), words, reason: '$paise'));
  });

  test('cleanDecimal', () {
    expect(cleanDecimal('830.000'), '830');
    expect(cleanDecimal('45.875'), '45.875');
    expect(cleanDecimal('8.50'), '8.5');
    expect(cleanDecimal('5'), '5');
  });
}
