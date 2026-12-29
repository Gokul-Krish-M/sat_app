"""Finalized salary slip as a PDF: the same details the app shows on the slip screen
(net pay, rates used, earnings, attendance summary, daily breakdown).

Built with fpdf2's core fonts, which only cover Latin-1, so amounts are written
"Rs. 12,345.00" rather than with the rupee sign.
"""

from datetime import date, datetime
from decimal import Decimal

from fpdf import FPDF

# A4 portrait, 15 mm margins -> 180 mm of usable width.
_W = 180
_INK = (33, 37, 41)
_MUTED = (108, 117, 125)
_LINE = (206, 212, 218)
_FILL = (241, 243, 245)
_ACCENT = (25, 85, 160)

_LINE_HINTS = {
    "days": "full shifts x wage per shift",
    "holidays": "days worked x rate",
    "sundays": "days worked x rate",
    "overtime": "hours x rate per hour",
}


def clean(v) -> str:
    """'8.00' -> '8', '2.50' -> '2.5' (as the app shows quantities and rates)."""
    if v is None:
        return ""
    s = str(v)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def rupees(v) -> str:
    """Decimal/str -> 'Rs. 12,34,567.00' (Indian grouping, like the app)."""
    d = Decimal(str(v)).quantize(Decimal("0.01"))
    sign = "-" if d < 0 else ""
    whole, frac = f"{abs(d):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"Rs. {sign}{whole}.{frac}"


def _dt(v) -> datetime | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))


def _time(v) -> str:
    t = _dt(v)
    return t.strftime("%I:%M %p").lstrip("0") if t else "-"


def _day(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def _latin1(s: str) -> str:
    """Core fonts are Latin-1 only: swap the few characters the data may contain."""
    s = (s.replace("₹", "Rs. ").replace("—", "-").replace("–", "-").replace("→", "->")
         .replace("×", "x").replace("’", "'"))
    return s.encode("latin-1", "replace").decode("latin-1")


class _Doc(FPDF):
    def __init__(self, footer_note: str):
        super().__init__(format="A4", unit="mm")
        self.footer_note = footer_note
        self.set_margins(15, 15, 15)
        self.set_auto_page_break(True, margin=18)
        self.alias_nb_pages()

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*_MUTED)
        self.cell(_W / 2, 5, self.footer_note)
        self.cell(_W / 2, 5, f"Page {self.page_no()} of {{nb}}", align="R")

    # -------- helpers

    def text_(self, s: str) -> str:
        return _latin1(s)

    def heading(self, title: str):
        if self.get_y() > 250:
            self.add_page()
        self.ln(4)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*_ACCENT)
        self.cell(_W, 7, self.text_(title.upper()), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*_ACCENT)
        self.set_line_width(0.4)
        self.line(self.l_margin, self.get_y(), self.l_margin + _W, self.get_y())
        self.ln(2)
        self.set_text_color(*_INK)

    def grid(self, items: list[tuple[str, str]], cols: int):
        """Label / value boxes, `cols` per row (like the app's stat tiles)."""
        w = _W / cols
        self.set_draw_color(*_LINE)
        self.set_line_width(0.2)
        for i in range(0, len(items), cols):
            x0, y0 = self.l_margin, self.get_y()
            for j, (label, value) in enumerate(items[i:i + cols]):
                x = x0 + j * w
                self.set_fill_color(*_FILL)
                self.rect(x, y0, w, 13, style="DF")
                self.set_xy(x + 2, y0 + 1.5)
                self.set_font("Helvetica", "", 7.5)
                self.set_text_color(*_MUTED)
                self.cell(w - 4, 4, self.text_(label))
                self.set_xy(x + 2, y0 + 6)
                self.set_font("Helvetica", "B", 10)
                self.set_text_color(*_INK)
                self.cell(w - 4, 5, self.text_(value))
            self.set_xy(x0, y0 + 13)
        self.ln(1)


def render(slip, company_name: str = "", generated_at: datetime | None = None) -> bytes:
    """`slip` is the app's SlipOut (a finalized one): returns the PDF bytes."""
    month = date(slip.year, slip.month, 1).strftime("%B %Y")
    generated_at = generated_at or datetime.now()
    pdf = _Doc(f"{slip.emp_code} - {month} - generated {generated_at:%d %b %Y %I:%M %p}")
    pdf.set_title(f"Salary slip {slip.emp_code} {month}")
    pdf.set_author(company_name or "SAT Clock-in")
    pdf.add_page()
    t = pdf.text_

    # -------- title block
    if company_name:
        pdf.set_font("Helvetica", "B", 16)
        pdf.set_text_color(*_INK)
        pdf.cell(_W, 8, t(company_name), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_text_color(*_ACCENT)
    pdf.cell(_W, 7, "SALARY SLIP", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(*_MUTED)
    pdf.cell(_W, 6, t(f"For the month of {month}"), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    # -------- employee details
    finalized = _dt(slip.finalized_at)
    details = [
        ("Employee name", slip.name),
        ("Employee number", slip.emp_code),
        ("Pay period", month),
        ("Slip date", _day(slip.slip_date).strftime("%d %b %Y")),
        ("Status", "Finalized"),
        ("Finalized on", finalized.strftime("%d %b %Y, %I:%M %p") if finalized else "-"),
    ]
    pdf.set_draw_color(*_LINE)
    pdf.set_line_width(0.2)
    half = _W / 2
    for i in range(0, len(details), 2):
        for label, value in details[i:i + 2]:
            pdf.set_font("Helvetica", "", 9)
            pdf.set_text_color(*_MUTED)
            pdf.cell(32, 7, t(label), border="B")
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(*_INK)
            pdf.cell(half - 32, 7, t(str(value)), border="B")
        pdf.ln(7)

    # -------- net pay
    pdf.ln(4)
    y = pdf.get_y()
    pdf.set_fill_color(225, 236, 250)
    pdf.set_draw_color(*_ACCENT)
    pdf.rect(pdf.l_margin, y, _W, 22, style="DF")
    pdf.set_xy(pdf.l_margin + 4, y + 2.5)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_text_color(*_MUTED)
    pdf.cell(80, 4, "NET PAY")
    pdf.set_xy(pdf.l_margin + 4, y + 7)
    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(*_ACCENT)
    pdf.cell(_W - 8, 8, rupees(slip.total))
    pdf.set_xy(pdf.l_margin + 4, y + 15.5)
    pdf.set_font("Helvetica", "I", 9)
    pdf.set_text_color(*_INK)
    pdf.cell(_W - 8, 5, t(slip.amount_in_words))
    pdf.set_xy(pdf.l_margin, y + 22)

    # -------- notes (same warnings the app shows)
    if slip.warnings:
        pdf.ln(3)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*_MUTED)
        for w in slip.warnings:
            pdf.multi_cell(_W, 4.5, t(f"Note: {w}"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(*_INK)

    # -------- rates used
    c = slip.config
    shift = clean(c.get("shift_hours") or "8")

    def money(k: str) -> str:
        return rupees(c[k])

    pdf.heading("Rates used on this slip")
    pdf.grid([
        ("Shift", f"{shift} h"),
        ("Daily wage", money("daily_wage")),
        ("Overtime", f"{money('ot_rate')}/h"),
        ("Transport", f"{money('transport')}/mo"),
        ("Sunday", money("sunday_rate") if c.get("sunday_eligible") else "Not eligible"),
        ("Holiday", money("holiday_rate") if c.get("holiday_eligible") else "Not eligible"),
    ], cols=3)

    # -------- earnings
    pdf.heading("Earnings")
    widths = (78, 30, 32, 40)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(*_FILL)
    pdf.set_draw_color(*_LINE)
    pdf.set_line_width(0.2)
    for w, h, a in zip(widths, ("Item", "Qty", "Rate (Rs.)", "Amount (Rs.)"), "LCCR"):
        pdf.cell(w, 7, h, border="B", align=a, fill=True)
    pdf.ln(7)
    for ln in slip.lines:
        y0 = pdf.get_y()
        hint = _LINE_HINTS.get(ln["key"])
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(widths[0], 5.5 if hint else 9, t(ln["label"]))
        if hint:
            pdf.set_xy(pdf.l_margin, y0 + 5)
            pdf.set_font("Helvetica", "", 7.5)
            pdf.set_text_color(*_MUTED)
            pdf.cell(widths[0], 3.5, hint)
            pdf.set_text_color(*_INK)
        pdf.set_xy(pdf.l_margin + widths[0], y0)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(widths[1], 9, clean(ln["quantity"]) or "-", align="C")
        pdf.cell(widths[2], 9, clean(ln["rate"]) or "-", align="C")
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(widths[3], 9, rupees(ln["amount"]).removeprefix("Rs. "), align="R")
        pdf.ln(9)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + _W, pdf.get_y())
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(_W - widths[3], 9, "Total")
    pdf.set_text_color(*_ACCENT)
    pdf.cell(widths[3], 9, rupees(slip.total), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*_INK)

    # -------- attendance summary
    m = slip.summary
    pdf.heading("Attendance")
    pdf.grid([
        ("Days worked", str(m["days_worked"])),
        (f"Shifts ({shift} h)", str(m["shifts"])),
        ("Total hours", clean(m["total_hours"])),
        ("Overtime hours", clean(m["overtime_hours"])),
        ("Sundays worked", str(m["sundays_worked"])),
        ("Holidays worked", str(m["holidays_worked"])),
    ], cols=3)

    # -------- daily breakdown
    pdf.heading(f"Daily breakdown ({len(slip.days)} days)")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*_MUTED)
    pdf.cell(_W, 4.5, t(f"{shift} h or more is one shift; a shorter day is paid as overtime."),
             new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*_INK)
    cols = (("Date", 18, "L"), ("Day", 12, "L"), ("In", 22, "C"), ("Out", 30, "C"),
            ("Hours", 16, "C"), ("Shift", 14, "C"), ("OT h", 16, "C"), ("Note", 52, "L"))

    def header_row():
        pdf.set_draw_color(*_LINE)
        pdf.set_line_width(0.2)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_fill_color(*_FILL)
        for name, w, a in cols:
            pdf.cell(w, 6.5, name, border="B", align=a, fill=True)
        pdf.ln(6.5)

    if not slip.days:
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(_W, 7, "No attendance this month.", new_x="LMARGIN", new_y="NEXT")
    else:
        header_row()
        for d in slip.days:
            if pdf.will_page_break(6):
                pdf.add_page()
                header_row()
            day = _day(d.day)
            first_in, last_out = _dt(d.first_in), _dt(d.last_out)
            out = _time(last_out) if last_out else "-"
            if first_in and last_out and last_out.date() != first_in.date():
                out += " (next day)"
            notes = []
            if d.is_sunday:
                notes.append("Sunday")
            if d.is_holiday:
                notes.append(d.holiday_name or "Holiday")
            if d.missing_out:
                notes.append("No clock-out: not counted")
            pdf.set_font("Helvetica", "", 8.5)
            pdf.set_text_color(*(_INK if not d.missing_out else (176, 96, 0)))
            values = (day.strftime("%d %b"), day.strftime("%a"), _time(first_in), out,
                      clean(d.worked_hours), str(d.shifts), clean(d.overtime_hours),
                      ", ".join(notes))
            for (_, w, a), v in zip(cols, values):
                pdf.cell(w, 6, t(v), border="B", align=a)
            pdf.ln(6)
        pdf.set_text_color(*_INK)

    # -------- signatures
    if pdf.will_page_break(28):
        pdf.add_page()
    pdf.ln(18)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_draw_color(*_INK)
    y = pdf.get_y()
    pdf.line(pdf.l_margin, y, pdf.l_margin + 60, y)
    pdf.line(pdf.l_margin + _W - 60, y, pdf.l_margin + _W, y)
    pdf.cell(60, 6, "Employee signature")
    pdf.cell(_W - 120, 6, "")
    pdf.cell(60, 6, "Authorised signatory", align="R")

    return bytes(pdf.output())
