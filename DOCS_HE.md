# תיעוד מלא — Garmin Coach (מאמן אישי אוטומטי מבוסס Garmin ו-Gemini)

תיקיית הפרויקט: `C:\Users\dorde\.gemini\antigravity\scratch\garmin-coach`

מסמך זה מרכז את הארכיטקטורה, מבנה הקבצים, ההגדרות, פקודות ההרצה, סכימת בסיס הנתונים, התזמון ב-Windows ופתרון תקלות נפוצות.

---

## 1. סקירה כללית ותזרים העבודה

המערכת בנויה ב-Python (`3.11+`, פועלת בתוך `.venv`) ומבצעת את השלבים הבאים:

1. **התחברות ושליפה מ-Garmin Connect** (`garmin_coach/garmin_client.py`):
   - משתמשת בספריית `garminconnect` (`0.3.22`) ובטוקנים שמורים בתיקייה `.garmin_tokens\` כדי לא לדרוש הזנת סיסמה או קוד אימות (MFA) בכל הרצה יומית.
   - עבור כל אימון חדש שולפת: סיכום האימון, סדרת זמנים מלאה (`details`: דופק, מהירות, קדנס, הספק וגובה לפי שניות/דגימות), זמנים באזורי דופק (`hrTimeInZones`), הקפות (`splits`), מזג אוויר, סטים לאימוני כוח (`exerciseSets`), ודופק יומי/מנוחה (`get_heart_rates`).
2. **ארכיון היסטורי ב-SQLite** (`garmin_coach/db.py`):
   - שומרת את כל האימונים, דגימות הדופק ההיסטוריות ודוחות האימון בקובץ המקומי `data/garmin_coach.db`.
3. **חישוב מדדים כמותיים ואגרגציה יומית** (`garmin_coach/analyzer.py`):
   - מאחדת את כל האימונים שבוצעו באותו תאריך לסיכום יומי אחד (משך כולל, מרחק כולל, קלוריות, עומס מצטבר, דופק ממוצע משוקלל ודופק מקסימלי), לצד פירוט מלא של כל אימון בנפרד.
   - מחשבת סחיפת דופק (`hr_drift_pct`), צימוד אירובי (`aerobic_decoupling_pct`), אחוז מרזרבת הדופק (`pct_hr_reserve`), נפח ועומס 7 ימים מול 28 ימים, יחס עומס אקוטי-כרוני (`acute_to_chronic_ratio` / ACWR) וקו בסיס לכל ענף ספורט.
4. **הפקת תובנות אימון בעברית עם Gemini** (`garmin_coach/coach.py`):
   - שולחת את הנתונים הכמותיים ואת ההיסטוריה ל-Gemini API (`google-genai`, ברירת מחדל: `gemini-3.5-flash-lite`) ומפיקה ניתוח בעברית בסגנון מאמן אישי.
   - כוללת מנגנון ניסיון חוזר אוטומטי (`4s`, `8s`) בשגיאות זמניות (`429` / `5xx`), וגיבוי דטרמיניסטי מקומי (`rule-based-fallback`) אם השרת לא זמין.
5. **שליחת מייל יומי אחת ליום בלבד ושמירת Markdown** (`garmin_coach/notifier.py`):
   - שומרת עותק Markdown בתיקייה `data/reports/`.
   - שולחת מייל HTML מותאם לעברית מימין-לשמאל (`dir="rtl" lang="he"`) + גרסת טקסט רגיל דרך SMTP (Gmail App Password).
   - מונעת שליחה כפולה באותו יום בעזרת הטבלה `daily_coaching_reports`.

---

## 2. מבנה הקבצים בפרויקט

```text
garmin-coach/
├── .venv/                       # סביבת Python מבודדת עם כל התלויות
├── .garmin_tokens/              # טוקני OAuth שמורים של Garmin Connect (נוצר ב-login)
├── .env                         # הגדרות וסיסמאות מקומיות (לא נשמר ב-Git)
├── .env.example                 # תבנית הגדרות לדוגמה
├── .gitignore                   # החרגות Git (.env, .venv, .garmin_tokens, data)
├── pyproject.toml               # הגדרת החבילה, תלויות והגדרות pytest
├── README.md                    # תיעוד תמציתי באנגלית
├── DOCS_HE.md                   # קובץ תיעוד מפורט זה בעברית
├── run_daily.py                 # נקודת כניסה להרצת ה-CLI
├── garmin_coach/
│   ├── __init__.py
│   ├── config.py                # טעינת הגדרות מ-.env וממשתני סביבה (AppConfig)
│   ├── garmin_client.py         # חיבור ל-Garmin Connect ושליפת אימונים והיסטוריה
│   ├── db.py                    # סכמת SQLite, שמירה, שאילתות ומניעת כפילות יומית
│   ├── analyzer.py              # ניתוח דופק, סחיפה, ACWR ואגרגציה יומית
│   ├── coach.py                 # בניית פרומפט ל-Gemini, ריטריי וגיבוי מקומי
│   ├── notifier.py              # המרת Markdown ל-HTML RTL ושליחת SMTP
│   └── cli.py                   # מימוש הפקודות: login, daily, backfill, analyze, stats
├── data/
│   ├── garmin_coach.db          # בסיס הנתונים ההיסטורי ב-SQLite
│   └── reports/                 # ארכיון דוחות Markdown מקומיים לפי תאריך/אימון
└── tests/
    ├── test_db.py               # בדיקות SQLite ופענוח טלמטריית דופק
    ├── test_analyzer.py         # בדיקות סחיפת דופק, ACWR ואגרגציה של מספר אימונים
    ├── test_coach.py            # בדיקות ריטריי 503, גיבוי מקומי ועברית
    └── test_cli_and_notifier.py # בדיקות CLI יומי, backfill, מניעת כפילות ו-HTML RTL
```

---

## 3. קובץ ההגדרות (`.env`)

כל ההגדרות נטענות מתוך `.env` דרך `AppConfig.from_env` (`garmin_coach/config.py`):

| משתנה | תיאור | ברירת מחדל / דוגמה |
|---|---|---|
| `GARMIN_EMAIL` | כתובת המייל של חשבון Garmin Connect | `you@example.com` |
| `GARMIN_PASSWORD` | סיסמת Garmin (אופציונלי למחוק לאחר `login` מוצלח) | — |
| `GARMIN_IS_CN` | האם מדובר בחשבון Garmin סין | `false` |
| `GARMIN_TOKEN_DIR` | תיקיית שמירת טוקנים | `.garmin_tokens` |
| `GARMIN_DB_PATH` | נתיב לקובץ SQLite | `data/garmin_coach.db` |
| `REPORTS_DIR` | תיקיית שמירת דוחות Markdown | `data/reports` |
| `GEMINI_API_KEY` | מפתח API מ-Google AI Studio | `AIza...` |
| `GEMINI_MODEL` | שם מודל Gemini | `gemini-3.5-flash-lite` |
| `REPORT_LANGUAGE` | שפת הדוח והמייל (`Hebrew` / `English`) | `Hebrew` |
| `DAILY_SEND_AFTER_HOUR` | אופציונלי: שעה מקומית (`0`–`23`) שממנה מותר לשלוח את המייל היומי. אם ריק — נשלח בבדיקה הראשונה שבה נמצא אימון (בכל מקרה מקסימום מייל 1 ליום) | ריק (או `20` לשליחה רק מ-20:00) |
| `ATHLETE_GOAL` | מטרת האימון להתאמת המלצות המאמן | `Improve aerobic fitness...` |
| `ATHLETE_MAX_HR` | דופק מקסימלי לחישוב אחוזים ואזורים | `190` |
| `ATHLETE_RESTING_HR` | דופק מנוחה כגיבוי אם אין נתון יומי מ-Garmin | `55` |
| `SMTP_HOST` | שרת SMTP לשליחת מיילים | `smtp.gmail.com` |
| `SMTP_PORT` | פורט SMTP (`587` עבור STARTTLS, `465` עבור SSL) | `587` |
| `SMTP_USE_TLS` | הפעלת הצפנת STARTTLS | `true` |
| `SMTP_USERNAME` | כתובת חשבון השולח (מומלץ Gmail ייעודי) | `coach@gmail.com` |
| `SMTP_PASSWORD` | סיסמת אפליקציה (App Password בן 16 תווים ב-Gmail) | — |
| `EMAIL_FROM` | כתובת השולח המוצגת במייל | כמו `SMTP_USERNAME` |
| `EMAIL_TO` | הכתובת שאליה נשלח הדוח (אפשר כמה כתובות מופרדות בפסיק) | המייל האישי שלך |

---

## 4. מדריך פקודות מלא (CLI)

הרצה מתוך תיקיית הפרויקט עם הפייתון של הסביבה הווירטואלית:
```powershell
cd C:\Users\dorde\.gemini\antigravity\scratch\garmin-coach
.\.venv\Scripts\python.exe run_daily.py <command> [options]
```

### `login` — התחברות ראשונית ושמירת טוקנים
```powershell
.\.venv\Scripts\python.exe run_daily.py login
```
מבצעת התחברות אינטראקטיבית (ומבקשת קוד MFA/2FA במידת הצורך) ושומרת את הטוקנים ב-`.garmin_tokens\`.

### `daily` — בדיקה יומית ושליחת סיכום מאוחד (ברירת המחדל)
```powershell
.\.venv\Scripts\python.exe run_daily.py daily
```
- בודקת את הפעילויות האחרונות ב-Garmin Connect, שומרת כל אימון חדש ב-SQLite.
- מאחדת את **כל האימונים מאותו תאריך** לדוח יומי אחד, ושולחת **לכל היותר מייל 1 ליום** (אם מייל כבר נשלח לתאריך מסוים, הרצות נוספות באותו יום רק ישמרו אימונים חדשים בלי לשלוח מייל נוסף).
- **דגלים שימושיים:**
  - `--check-limit 10` — כמות פעילויות אחרונות לבדיקה (ברירת מחדל: `10`).
  - `--dry-run` — מריץ ניתוח ומדפיס למסך ושומר Markdown בלי לשלוח מייל.
  - `--no-ai` — משתמש בדוח כמותי מקומי ללא פנייה ל-Gemini.
  - `--send-after-hour 20` — דוחה את שליחת המייל של היום עד לשעה 20:00 כדי לאחד אימוני בוקר וערב (דורס את `DAILY_SEND_AFTER_HOUR`).

### `backfill` — הורדת היסטוריה מלאה ל-SQLite
```powershell
.\.venv\Scripts\python.exe run_daily.py backfill
```
סורקת את כל האימונים ההיסטוריים ב-Garmin Connect (מדלגת אוטומטית על אימונים שכבר קיימים ב-SQLite, כך שאפשר לעצור ולהמשיך בכל שלב).
- **דגלים:**
  - `--limit 25` — הגבלת כמות אימונים לשליפה.
  - `--page-size 50` — גודל עמוד מול API של Garmin.
  - `--pause 0.25` — השהיה בשניות בין קריאות למניעת חסימות.
  - `--refresh` — עדכון מחדש גם לאימונים שכבר קיימים במסד.
  - `--skip-details` — שמירת סיכומים בלבד ללא סדרות דופק (מהיר יותר).

### `analyze` — ניתוח חוזר מהמאגר המקומי (ללא פנייה ל-Garmin)
```powershell
# ניתוח והדפסה של האימון האחרון
.\.venv\Scripts\python.exe run_daily.py analyze

# ניתוח ושליחת מייל של האימון האחרון מסוג מסוים (למשל שחייה / ריצה)
.\.venv\Scripts\python.exe run_daily.py analyze --type swimming --send-email

# ניתוח יומי מצרפי ושליחת מייל עבור תאריך ספציפי (כל האימונים באותו יום)
.\.venv\Scripts\python.exe run_daily.py analyze --date 2026-12-04 --send-email

# ניתוח של אימון ספציפי לפי Activity ID
.\.venv\Scripts\python.exe run_daily.py analyze --activity-id 25235557410 --send-email
```
*(תומך גם בדגל `--no-ai` לשימוש במנוע המקומי.)*

### `stats` — סטטיסטיקות על המאגר המקומי
```powershell
.\.venv\Scripts\python.exe run_daily.py stats
```
מציגה כמה אימונים שמורים, טווח תאריכים, מספר דגימות דופק, כמות דוחות וחלוקה לפי סוגי ספורט.

---

## 5. מבנה בסיס הנתונים (`data/garmin_coach.db`)

| טבלה | תפקיד | שדות מרכזיים |
|---|---|---|
| `activities` | טבלה ראשית של כלל האימונים | `activity_id` (PK), `activity_name`, `activity_type`, `start_time_local`, `duration_sec`, `distance_m`, `average_hr`, `max_hr`, `training_load`, `raw_*_json`, `is_historical` |
| `activity_hr_samples` | דגימות זמן רציפות לכל אימון | `activity_id`, `sample_index`, `timestamp_ms`, `elapsed_sec`, `heart_rate`, `speed_mps`, `cadence`, `power_w`, `elevation_m` |
| `activity_hr_zones` | זמן בכל אזור דופק | `activity_id`, `zone_number`, `zone_low_hr`, `secs_in_zone` |
| `daily_health_context` | מדדי בריאות יומיים | `date_str` (PK), `resting_hr`, `min_hr`, `max_hr`, `raw_hr_json` |
| `coaching_reports` | דוחות לפי אימון בודד (`analyze`) | `id`, `activity_id`, `created_at`, `model_name`, `metrics_json`, `report_markdown`, `email_sent` |
| `daily_coaching_reports` | דוחות יומיים מצרפיים ומעקב אי-כפילות (`daily`) | `report_date` (PK), `activity_ids_json`, `model_name`, `metrics_json`, `report_markdown`, `email_sent`, `email_sent_at` |

### דוגמה לשאילתה על ההיסטוריה ב-SQLite
```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('data/garmin_coach.db'); print(c.execute('SELECT substr(start_time_local,1,7) AS month, COUNT(*), ROUND(SUM(distance_m)/1000,1) FROM activities GROUP BY month ORDER BY month DESC LIMIT 12').fetchall())"
```

---

## 6. תזמון אוטומטי ב-Windows (Task Scheduler)

המשימה הרשומה במחשב נקראת **`GarminCoachDaily`** ומריצה את:
`C:\Users\dorde\.gemini\antigravity\scratch\garmin-coach\.venv\Scripts\python.exe run_daily.py daily`

### פעולות שימושיות ב-PowerShell:
```powershell
# בדיקת מצב המשימה וזמני ההרצה
Get-ScheduledTask -TaskName "GarminCoachDaily"
(Get-ScheduledTask -TaskName "GarminCoachDaily").Triggers | Select-Object StartBoundary
Get-ScheduledTaskInfo -TaskName "GarminCoachDaily"

# הרצה ידנית מיידית לבדיקה
Start-ScheduledTask -TaskName "GarminCoachDaily"

# עדכון שעות ההרצה היומיות (למשל: 10:00, 13:00, 18:00, 21:30)
$Triggers = @(
  New-ScheduledTaskTrigger -Daily -At 10:00
  New-ScheduledTaskTrigger -Daily -At 13:00
  New-ScheduledTaskTrigger -Daily -At 18:00
  New-ScheduledTaskTrigger -Daily -At 21:30
)
Set-ScheduledTask -TaskName "GarminCoachDaily" -Trigger $Triggers
```

- **מה קורה כשהמחשב במצב שינה (Sleep)?** בזכות `-StartWhenAvailable`, אם המחשב היה ישן בשעה המתוזמנת, Windows יריץ את המשימה מיד לאחר שהמחשב יתעורר.
- **ריבוי אימונים באותו יום:** אם תרצה לוודא שאימון בוקר ואימון ערב נכנסים יחד לאותו מייל, הגדר `DAILY_SEND_AFTER_HOUR=20` ב-`.env` (הרצות של 10:00, 13:00 ו-18:00 ישמרו את האימונים ב-SQLite, וההרצה של 21:30 תשלח מייל אחד מסכם לשניהם).

---

## 7. בדיקות אוטומטיות ותחזוקה

להרצת כל בדיקות היחידה והאינטגרציה:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

### פתרון תקלות נפוצות
- **שגיאת התחברות Garmin / פקיעת תוקף טוקן:** הריצו מחדש `.\.venv\Scripts\python.exe run_daily.py login` והזינו קוד MFA אם תתבקשו.
- **עומס זמני ב-Gemini (`503 Service Unavailable`):** הקוד מנסה אוטומטית שוב (עד 3 ניסיונות עם המתנה של `4s` ו-`8s`), ואם השרת עדיין עמוס — מפיק דוח כמותי מקומי בעברית כדי שהמייל היומי לא ייעלם.
- **שגיאת אימות מייל (`SMTPAuthenticationError`):** ב-Gmail חובה להשתמש ב-**App Password** בן 16 תווים מחשבון השולח (לאחר הפעלת אימות דו-שלבי), ולא בסיסמה הרגילה של החשבון.
