"""Load the company's payroll: the 14 employees, their salary rates, and national holidays.

Safe to run again: existing employees are matched by name, and rates an admin has
already edited are never overwritten (use --reset-rates to restore these values).

Usage:  python -m scripts.seed_salary [--reset-rates]
"""

import sys
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Holiday, Role, SalaryConfig, SalaryConfigHistory, User
from app.services.employees import next_emp_code
from app.services.salary import config_values

# name, daily wage (8 h), transport / month, OT rate / hour
EMPLOYEES = [
    ("A. Sundar Raj", "830", "2000", "103.75"),
    ("TD. Vinoth", "700", "2500", "87.50"),
    ("Bahadur", "434", "0", "54.25"),
    ("K. Nagaraj", "540", "0", "67.50"),
    ("Vigneswaran", "550", "2000", "68.75"),
    ("Kalidas", "500", "0", "62.50"),
    ("Ramasamy", "850", "0", "106.25"),
    ("Chandra Praba", "420", "0", "52.50"),
    ("Mukesh Murmu", "390", "0", "48.75"),
    ("Anil Baskey", "367", "0", "45.875"),
    ("Munnalal", "367", "0", "45.875"),
    ("Ramlal", "400", "0", "50"),
    ("Ramesh", "500", "0", "62.50"),
    ("Balamurugan", "500", "0", "150"),
]

# Sunday and national-holiday pay do not apply to these employees (amounts are zero).
NO_SUNDAY_HOLIDAY_PAY = {
    "Bahadur", "Ramasamy", "Mukesh Murmu", "Anil Baskey", "Munnalal", "Ramlal", "Chandra Praba",
}

NATIONAL_HOLIDAYS = [(1, 26, "Republic Day"), (8, 15, "Independence Day"),
                     (10, 2, "Gandhi Jayanti")]


def seed(db, reset_rates: bool = False, years=range(2025, 2028)) -> dict:
    stats = {"employees_created": 0, "rates_set": 0, "holidays_added": 0}
    for name, wage, transport, ot in EMPLOYEES:
        user = db.scalar(select(User).where(User.name == name))
        if user is None:
            # No phone yet: login is blocked until the admin adds a mobile number and
            # password (Employees -> Edit). They can clock in on a shared phone.
            user = User(emp_code=next_emp_code(db), name=name, role=Role.EMPLOYEE,
                        has_phone=False)
            db.add(user)
            db.flush()
            stats["employees_created"] += 1
        cfg = db.scalar(select(SalaryConfig).where(SalaryConfig.user_id == user.id))
        if cfg is not None and not reset_rates:
            continue
        if cfg is None:
            cfg = SalaryConfig(user_id=user.id)
            db.add(cfg)
        eligible = name not in NO_SUNDAY_HOLIDAY_PAY
        cfg.daily_wage, cfg.transport, cfg.ot_rate = Decimal(wage), Decimal(transport), Decimal(ot)
        cfg.sunday_rate = cfg.holiday_rate = Decimal("200")
        cfg.sunday_eligible = cfg.holiday_eligible = eligible
        db.flush()
        db.add(SalaryConfigHistory(user_id=user.id, values=config_values(cfg),
                                   note="initial company rates"))
        stats["rates_set"] += 1
    for year in years:
        for m, d, hname in NATIONAL_HOLIDAYS:
            day = date(year, m, d)
            if not db.scalar(select(Holiday).where(Holiday.day == day)):
                db.add(Holiday(day=day, name=hname))
                stats["holidays_added"] += 1
    db.commit()
    return stats


def main() -> None:
    with SessionLocal() as db:
        print(seed(db, reset_rates="--reset-rates" in sys.argv))


if __name__ == "__main__":
    main()
