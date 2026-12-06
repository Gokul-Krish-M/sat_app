DateTime? _dt(dynamic v) => v == null ? null : DateTime.parse(v as String).toLocal();

class SalaryConfig {
  final String dailyWage, shiftHours, transport, otRate, sundayRate, holidayRate;
  final bool sundayEligible, holidayEligible;

  SalaryConfig.fromJson(Map<String, dynamic> j)
      : dailyWage = j['daily_wage'],
        shiftHours = j['shift_hours'] ?? '8',
        transport = j['transport'],
        otRate = j['ot_rate'],
        sundayRate = j['sunday_rate'],
        holidayRate = j['holiday_rate'],
        sundayEligible = j['sunday_eligible'],
        holidayEligible = j['holiday_eligible'];
}

class SalaryEmployee {
  final int userId;
  final String empCode, name;
  final bool active;
  final SalaryConfig config;

  SalaryEmployee.fromJson(Map<String, dynamic> j)
      : userId = j['user_id'],
        empCode = j['emp_code'],
        name = j['name'],
        active = j['active'],
        config = SalaryConfig.fromJson(j['config']);
}

class SlipLine {
  final String key, label;
  final String? quantity, rate, autoQuantity, autoRate;
  final String amount, autoAmount;
  final List<String> edited;

  SlipLine.fromJson(Map<String, dynamic> j)
      : key = j['key'],
        label = j['label'],
        quantity = j['quantity'],
        rate = j['rate'],
        amount = j['amount'],
        autoQuantity = j['auto_quantity'],
        autoRate = j['auto_rate'],
        autoAmount = j['auto_amount'],
        edited = List<String>.from(j['edited'] ?? const []);
}

class WorkDayRow {
  final DateTime day;
  final DateTime? firstIn, lastOut;
  final String workedHours, overtimeHours, holidayName;
  final int shifts;
  final bool isSunday, isHoliday, missingOut;

  WorkDayRow.fromJson(Map<String, dynamic> j)
      : day = DateTime.parse(j['day']),
        firstIn = _dt(j['first_in']),
        lastOut = _dt(j['last_out']),
        workedHours = j['worked_hours'],
        overtimeHours = j['overtime_hours'],
        holidayName = j['holiday_name'] ?? '',
        shifts = j['shifts'],
        isSunday = j['is_sunday'],
        isHoliday = j['is_holiday'],
        missingOut = j['missing_out'];
}

class SalarySlip {
  final int userId, year, month;
  final String empCode, name, status, total, amountInWords;
  final DateTime slipDate;
  final List<SlipLine> lines;
  final Map<String, dynamic> config, summary;
  final List<WorkDayRow> days;
  final List<String> warnings;
  final DateTime? finalizedAt;

  SalarySlip.fromJson(Map<String, dynamic> j)
      : userId = j['user_id'],
        year = j['year'],
        month = j['month'],
        empCode = j['emp_code'],
        name = j['name'],
        status = j['status'],
        total = j['total'],
        amountInWords = j['amount_in_words'],
        slipDate = DateTime.parse(j['slip_date']),
        lines = (j['lines'] as List).map((l) => SlipLine.fromJson(l)).toList(),
        config = Map<String, dynamic>.from(j['config']),
        summary = Map<String, dynamic>.from(j['summary']),
        days = (j['days'] as List).map((d) => WorkDayRow.fromJson(d)).toList(),
        warnings = List<String>.from(j['warnings'] ?? const []),
        finalizedAt = _dt(j['finalized_at']);

  bool get finalized => status == 'finalized';
  SlipLine line(String key) => lines.firstWhere((l) => l.key == key);
}

class Holiday {
  final int id;
  final DateTime day;
  final String name;

  Holiday.fromJson(Map<String, dynamic> j)
      : id = j['id'],
        day = DateTime.parse(j['day']),
        name = j['name'];
}
