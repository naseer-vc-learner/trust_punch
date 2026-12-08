# Attendance rule cases

The server (`backend/app/modules/policy/engine.py`) and the phone
(`lib/src/connected/policy/day_rules.dart`) each work out a person's day from
punches and a rule set. Both run every case here, so they cannot drift apart
unnoticed.

```bash
(cd backend && .venv/bin/pytest -q tests/unit/test_policy_engine.py)
flutter test test/policy_cases_test.dart
```

Changing the maths means changing both, and adding or changing a case.

## A case

| Field | Meaning |
|---|---|
| `rules` | Only what differs from the defaults (the field names of the API) |
| `day.shift` | `start`, `end`, optional `graceMinutes`; `null` when nobody was expected |
| `day.weeklyOff`, `day.holiday` | The kind of day |
| `day.now` | Set when the day is today; left out when it is over |
| `day.approvedOvertimeMinutes` | What was approved, if anything |
| `day.punches` | `type`, `at`, `site`, and `auto` / `corrected` / `clockSuspect` |
| `expect` | The whole result. **A field left out means zero, none or empty** |
| `demoStore` | The demo app's `AttendanceStore` must give the same answer |

Times are `HH:MM` or `HH:MM:SS` after the day's midnight; a night shift goes on
past `24:00` (`30:00` is six the next morning).
