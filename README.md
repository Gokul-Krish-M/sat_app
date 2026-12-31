# SAT Clock-in

Flutter app + FastAPI backend. Admin enrolls each employee's face; employees
clock in/out on their own phone by looking at the camera (optionally with a blink-or-smile
check), from inside an office's area if offices are set up. Staff without a
phone clock in on one of the 2–3 phones the admin marks as **shared**.

```
backend/   FastAPI + MySQL + face_recognition (dlib)
mobile/    Flutter app (Android / iOS)
```

## Backend

### 1. MySQL database (once)
```sql
CREATE DATABASE attendance CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'attendance'@'localhost' IDENTIFIED BY 'choose-a-password';
GRANT ALL PRIVILEGES ON attendance.* TO 'attendance'@'localhost';
```
Run as MySQL root: `sudo mysql`.

### 2. Python environment (no Docker)
```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install dlib-bin==20.0.1.post1 face_recognition_models==0.3.0
.venv/bin/pip install face_recognition==1.3.0 --no-deps   # avoids compiling dlib
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
```
If `dlib-bin` has no wheel for your Python version, run
`sudo apt install build-essential cmake libopenblas-dev liblapack-dev` and then
`pip install dlib`. That compiles dlib and takes 5–10 minutes.

### 3. Configure, migrate, create the first admin
```bash
cp .env.example .env        # set DATABASE_URL password and a long random JWT_SECRET
# The server refuses to start unless JWT_SECRET is 32+ random characters:
#   python -c "import secrets; print(secrets.token_urlsafe(48))"
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.create_admin 9876543210 "Your Name"   # mobile = login ID
# Passwords: min 8 characters. Where the prompt can't be used (e.g. Windows pipes),
# pass it as NEW_PASSWORD=... in the environment.
# Admin created before mobile login? Give it a number:
.venv/bin/python -m scripts.set_mobile ADMIN01 9876543210
```
`create_admin` is only for the **first** admin. Further admins are created in the app
(Employees → **Add employee** → Admin), confirmed with a Google Authenticator code.
Admin lost the phone with Google Authenticator? Unlink it, then they relink it in the app:
```bash
.venv/bin/python -m scripts.reset_2fa ADMIN01
```
Test data (local only): made-up attendance for an employee, from the 1st of last month to
yesterday (marked "fake data"; `--clear` removes exactly those events):
```bash
.venv/bin/python -m scripts.fake_attendance EMP001          # or: EMP001 2026-11-01 2026-11-30
.venv/bin/python -m scripts.fake_attendance EMP001 --clear
```
Face matching check (read-only): for each employee, how close their own clock-ins score
and how close the nearest *other* employee's face is, with a warning when they get close:
```bash
.venv/bin/python -m scripts.face_report
```

### 4. Run
```bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```
API docs (only with `ENABLE_DOCS=true` in `.env`): http://localhost:8000/docs

### 5. Production server
Steps 1–3 on the server (Ubuntu 22.04/24.04, 2 vCPU / 4 GB RAM is plenty for one site;
face matching needs CPU, not a GPU). Then:

**a. `.env`**: `JWT_SECRET` new and random (never the one from your laptop),
`ENABLE_DOCS=false`, a strong MySQL password, `TIMEZONE=Asia/Kolkata`,
`MEDIA_DIR=/var/lib/sat-attendance/media` (outside the code folder, so updates never touch it).

**b. Run it as a service**: `/etc/systemd/system/sat-attendance.service`
```ini
[Unit]
Description=SAT Clock-in API
After=network.target mysql.service

[Service]
User=attendance
WorkingDirectory=/opt/sat-attendance/backend
ExecStart=/opt/sat-attendance/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always

[Install]
WantedBy=multi-user.target
```
`sudo systemctl enable --now sat-attendance`; logs: `journalctl -u sat-attendance -f`.
`--proxy-headers` matters: without it every login looks like it comes from nginx's address,
and the wrong-password limit per address would lock out everyone at once.

**c. nginx + HTTPS** (release apps only talk to `https://`). Point a domain, e.g.
`attendance.yourcompany.com`, at the server, then:
```nginx
server {
    server_name attendance.yourcompany.com;
    client_max_body_size 50m;          # enrollment uploads up to 5 photos
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```
`sudo certbot --nginx -d attendance.yourcompany.com` adds the certificate and renews it.

**d. Firewall**: open only 22, 80 and 443 (`sudo ufw allow OpenSSH; sudo ufw allow 'Nginx Full'; sudo ufw enable`).
MySQL and port 8000 stay local.

**e. Backups (daily)**: the database *and* the media folder (face photos). Keep copies
off the server, and encrypt them: they contain face data and salaries.
```bash
mysqldump --single-transaction attendance | gzip > /backup/db-$(date +%F).sql.gz
tar czf /backup/media-$(date +%F).tgz -C /var/lib/sat-attendance media
```

**f. Updates**: `git pull`, `.venv/bin/pip install -r requirements.txt`,
`.venv/bin/alembic upgrade head`, `sudo systemctl restart sat-attendance`.
Back up the database first.

**g. First day**: create the first admin (step 3), log in on the admin phone, and link
Google Authenticator (menu ⋮). Then add employees and enroll their faces.

### Tests
```bash
.venv/bin/python -m pytest
# Tune the match threshold with real photos (<person>_<n>.jpg):
FACE_TEST_DIR=/path/to/photos .venv/bin/python -m pytest tests/test_engine.py -s
# Real-dlib liveness / replay / quality tests with the face_recognition sample photos
# (obama.jpg, obama2.jpg, biden.jpg from its examples/ folder):
FACE_SAMPLES_DIR=/path/to/samples .venv/bin/python -m pytest tests/test_engine.py
```

### Settings (`.env`)
| Key | Default | Meaning |
|---|---|---|
| `JWT_SECRET` | none | Required, 32+ random characters |
| `FACE_TOLERANCE` | `0.5` | Max face distance to accept. Lower = stricter. |
| `FACE_AMBIGUITY_MARGIN` | `0.08` | Reject if another employee's face is nearly as close (look-alikes) |
| `FACE_REPLAY_DISTANCE` | `0.08` | Closer than this to an enrolled photo / earlier selfie = replayed photo |
| `DUPLICATE_FACE_TOLERANCE` | `0.5` | Enrollment: median distance at which a face counts as already enrolled |
| `DUPLICATE_FACE_HARD_TOLERANCE` | `0.4` | Enrollment: one photo this close is enough to count as already enrolled |
| `MIN_SHARPNESS` / `MIN_BRIGHTNESS` | `12` / `40` | Photo quality limits |
| `FACE_FAIL_LIMIT` | `5` | Rejected attempts per employee in 15 min before a pause |
| `LOGIN_FAIL_LIMIT_MOBILE` | `5` | Wrong passwords per number in 15 min before a pause |
| `ENABLE_DOCS` | `false` | Expose `/docs` |
| `TIMEZONE` | `Asia/Kolkata` | Day boundaries for "today" / reports |
| `MEDIA_DIR` | `media` | Where photos are stored |
| `TOTP_GRACE_MINUTES` | `15` | After a Google Authenticator code, salary changes from that phone need no new code for this long (`0` = always ask) |
| `TOTP_ISSUER` | `SAT Clock-in` | Name shown above the code in Google Authenticator |
| `COMPANY_NAME` | empty | Company name at the top of downloaded salary slips (PDF) |

All face thresholds are in `app/core/config.py`; tune them with real staff photos.

## Mobile app
```bash
cd mobile
flutter run --dart-define=API_URL=http://<server-ip>:8000
flutter build apk --release --dart-define=API_URL=https://attendance.yourcompany.com
```
This gives one large APK (about 85 MB) that works on every phone. To share APKs directly
(WhatsApp, Drive), build one per phone type instead. They are about 34 MB:
```bash
flutter build apk --release --split-per-abi --target-platform android-arm,android-arm64 \
      --dart-define=API_URL=https://attendance.yourcompany.com
```
* `app-arm64-v8a-release.apk` (34 MB): for nearly every phone from about 2017 onward.
* `app-armeabi-v7a-release.apk` (28 MB): only for old or very cheap phones where the
  arm64 one says "App not installed".

For Google Play use `flutter build appbundle ...` (gives an `.aab`). Play then sends each
phone only its own part, about 30 MB.

**Release signing (once, before the first APK you hand out).** Every later update must be
signed with the same key, or phones refuse to install it. Create the key and keep two
backups (password manager + offline):
```bash
keytool -genkey -v -keystore ~/sat-attendance-release.jks -keyalg RSA -keysize 2048 \
        -validity 10000 -alias sat-attendance
```
Then create `mobile/android/key.properties` (git-ignored, never commit it):
```properties
storePassword=...
keyPassword=...
keyAlias=sat-attendance
storeFile=/home/you/sat-attendance-release.jks
```
Every computer that builds releases needs this same `.jks` file. Without `key.properties`
release builds stop with an error. For a test build that you won't hand out, add
`-P allowDebugSigning=true`.

Before each new release, raise `version:` in `pubspec.yaml` (`1.0.2+5001`: the number after
`+` must go up). It starts at 5000 because older APKs used numbers up to 4001.

**"App not installed" / "package conflicts with an existing package"**: the phone has a copy
signed with another key. Uninstall it fully, also from any work profile, Secure Folder or
Dual Apps (Settings → Apps → SAT Clock-in → Uninstall for all users), then install again.

**Icon, name and ID.** The app is called "SAT Clock-in" (`android:label` in
`AndroidManifest.xml`, `CFBundleDisplayName` on iOS). The Android app ID is
`com.sriammantech.clockin` (up to 1.0.0 it was `com.sat.attendance`; an old copy can stay
installed next to the new app and should be uninstalled). The iOS ID is `com.sat.attendance`.
Never change the ID after the first release: phones and Google Play treat a new ID as a different app. The logo is in `branding/`: `logo_1024.png`, a 512 px Play Store icon, and
`make_logo.py`, which redraws every Android icon size. To change it, run
`python make_logo.py out` and copy `out/res/*` to `mobile/android/app/src/main/res/`.
* Debug builds allow `http://`. Release builds need `https://`.
* iOS: ML Kit needs a real device. Set `platform :ios, '15.5'` in
  `ios/Podfile` after the first `pod install`.

## How it works
* **Employees.** The admin enters a name, a mobile number, whether they have a phone, and a password.
  The employee number (EMP001, EMP002, …) is assigned by the server. Employees log in with
  their mobile number and password. Staff without a phone need no mobile number or password.
* **Phones.** Anyone can log in on any phone, but clock-in/out works only on the employee's own
  registered phone. That is the first phone they log in on. On any other phone they see their
  attendance and history, with a note that clock-in is off there. Staff without a phone clock in
  on a shared phone, operated by its owner. Changed phones? The admin taps **Phones → Reset**
  on the old one, and the next phone they log in on becomes theirs.
* **Blink or smile check (Offices tab → switch, off by default).** Off: the camera takes the
  photo once one face is steady and straight, and the server checks the face match, photo
  quality, replays and look-alikes as below. A photo of the employee held up to the camera
  could then pass, so turn it on if that matters more than speed. On:
* **Clock-in.** The app asks the server for a one-time challenge; the **server** picks blink or
  smile. ML Kit guides the person on the phone, keeps live camera frames of the action (eyes
  open → closed, or neutral → smile) and takes the photo once it is done. The server then
  re-checks everything itself: the action from dlib face landmarks on those frames, that every
  frame is the same person, photo quality, and the match against that employee's enrollment
  photos (1:1). It also rejects replayed photos (same file, or a resized copy of an enrolled
  photo or an earlier selfie) and faces that fit another employee almost as well (look-alikes).
  A challenge works once, for 90 seconds, for that account, phone and person. The first
  accepted event of the day is IN, and after that it alternates OUT/IN; simultaneous requests
  can't record two events. Employees can clock out and back in any number of times a day
  (errands, lunch). Their hours are the sum of each IN→OUT, and time away isn't counted.
  The home screen says whether they are clocked in and since when, how long they've worked
  today, and shows a green **CLOCK IN** or red **CLOCK OUT** button. Rejected attempts are saved with the selfie and the reason
  (no_match / liveness / replay / ambiguous) for the admin to review. After 5 rejections in
  15 minutes that employee is paused.
* **Enrollment.** 3–5 separate, sharp, well-lit photos of one person. The server refuses the
  enrollment if the face is already enrolled for any other employee (even an inactive one),
  compared across all photos so a different angle or lighting doesn't hide a duplicate.
  Removing an employee frees their face. Very close look-alikes (e.g. identical twins) are
  also refused; that's a deliberate safety choice.
* **Sessions.** Changing a password, deactivating or removing an employee ends all of their
  logins. Repeated wrong passwords pause logins for that number (and for the client address).
  The last active admin cannot be deactivated.
* **Shared phones.** Admin → Phones → switch **Shared** on. That phone then shows
  **Clock in someone else**, which lists only staff marked "no phone". The face is still
  matched against the selected person. The dashboard shows which phone
  was used, for example "via Asha's phone". Shared phones only see a small thumbnail of each
  person's enrollment photo (full photos are admin-only).
* **Admin.** Attendance tab: Today / Yesterday / any date.
  Employees tab: add, enroll a face, edit, or remove. Removing someone deletes their face data and
  keeps their attendance history. **Show removed employees** lists them; ⋮ → **Add back as
  employee** re-hires one with the same employee number, history and salary rates (the mobile
  number and password can be changed there). Enroll their face again; the first phone they log
  in on becomes theirs. Bringing back an admin needs the Google Authenticator code.
* **Attendance sheet (CSV).** Attendance tab → menu (⋮):
  * **Download attendance (CSV)**: one month in the register layout. There is one row per
    employee: `NAMES`, then `1 in, 1 out, 1 diff, 1 shift, 1 overtime` for each day, then
    `REMARK, TOTAL HOURS, TOTAL SHIFT, TOTAL OVERTIME`. A last row marks Sundays and
    holidays and holds the grand totals. `diff` is hours worked as a decimal (10:55 am to 9:30 pm = 10.58).
    `shift` is 1 when diff reaches the employee's shift hours, and `overtime` is the rest (all of a short day).
  * **Import attendance (CSV)**: pick the month and a file in the same layout. You see a preview first and
    nothing is saved until you tap **Import**, which needs the Google Authenticator code.
    * **Names:** matched ignoring case, spaces and dots. An employee number (EMP001) also works.
      Unknown names are skipped, or added as employees without a phone if you turn that on.
    * **Times:** `7:00 pm`, `19:00` and `07:00` all work. Out before in means the next morning.
      When a time has no am/pm, `diff` decides between 7:00 and 19:00.
    * **Recalculated:** shift and overtime are recalculated from the times.
    * **Skipped, with a note:** a day with hours but no times, a day that already has app check-ins, and today or later.
    * **Fixing a flagged day:** a day with missing, unreadable or mismatching times has a **Fix** button in the preview.
      Pick the right in/out times, or mark the day **Absent**. The fix is used for this import only; the file isn't changed.
    * **Importing again:** importing the same month again replaces the earlier import for those employees.
      App check-ins are never changed.
* **Admin login needs Google Authenticator.** Every admin login asks for the 6-digit code.
  * **First login:** the app shows the linking step (**Open in Google Authenticator**, QR code
    or setup key), and the first code finishes logging in.
  * **Admins already logged in** without it linked are asked to log in again once.
  * **Lost the phone with the authenticator:** run `scripts.reset_2fa`. Their next login links
    a new one.
  * **Employees** log in with just their password.
* **Google Authenticator (admins).** These need a 6-digit code from Google Authenticator:
  salary rates (including **Salary → Add to payroll**), saving or finalizing a salary slip,
  adding or removing holidays, importing attendance, and creating, changing or removing an admin.
  It is linked at the first login. To move it to a new phone: Attendance tab → menu (⋮) →
  **Google Authenticator** → **Move to new phone**. A code works only once,
  and 5 wrong codes lock that admin out for 15 minutes. After a code, salary changes from the
  same phone don't ask again for 15 minutes (`TOTP_GRACE_MINUTES`); admin-account changes
  always ask.
* **Shift hours.** Each employee's salary rates include their shift length (default 8 h,
  1–24 h). A day with at least that many hours is one shift and the rest is overtime; a
  shorter day is paid entirely as overtime. Attendance history splits regular / overtime
  hours at the same length. Changing it needs a Google Authenticator code, like other rates.
* **Downloading a salary slip (PDF).** Once a slip is finalized, its screen shows
  **Download payslip** (the phone's "Save as" screen, Downloads by default) and **Share**
  (WhatsApp, mail, Drive). The PDF holds everything on the slip screen: employee, month,
  net pay in figures and words, notes, the rates used, the earnings table, the attendance
  summary and the daily breakdown, plus signature lines. It is built from the frozen,
  finalized slip, so later rate or attendance changes never alter it. Drafts can't be
  downloaded. Set `COMPANY_NAME` in `.env` to print the company name at the top. Amounts
  are written "Rs." (the PDF's built-in fonts have no rupee sign).
* **Developer options and fake GPS (release builds on Android).** The app won't open while
  Developer options are on, because they're what fake GPS apps need. It shows **Open Developer
  options**, which goes straight to the switch, and continues by itself once they're off.
  Clock-in also refuses a location Android marks as fake. Debug builds (`flutter run`) skip
  both checks, for testing.
* **Offices (geo-fencing).** Admin → **Offices** → **Add office**: a name, the latitude and
  longitude, and the allowed radius (20–5000 m, 100 m+ recommended because indoor GPS is often
  20–50 m off).
  * **Location:** tap **Use my current location** while standing in the office, or paste
    "11.016844, 76.955832" from Google Maps (long-press the spot). **Check on Google Maps**
    shows the point.
  * **No active office:** clock-in works anywhere, as before.
  * **One or more offices:** the phone must send its location, and the server accepts it only
    within an office's radius (plus up to 50 m for the phone's GPS accuracy). Outside, it says
    how far away the nearest office is and records nothing.
  * **Shared phones:** these are checked the same way.
  * **Saved data:** latitude, longitude and accuracy are saved with every clock-in.
