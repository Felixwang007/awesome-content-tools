#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""time_probe.py — measure date/time boundaries that bite agent scripts.

Subcommands:
  parse     what fromisoformat / strptime accept, reject and silently reshape
  epoch     naive vs aware .timestamp(), the Windows 1970 blind spot, local offset tax
  compare   naive-vs-aware equality/ordering, mixed-offset sorting and lexicographic traps
  zone      ZoneInfo availability (tzdata), DST gap/fold and day arithmetic
  calendar  weekday numbering, %W/%U vs ISO %V/%G, leap day, month-end
  strftime  strftime padding flags per platform
  all       print every table as JSON
  selftest  run all assertions (exit 0 = pass)

Exit codes: 0 clean, 2 assertions failed, 3 no observation, 1 usage error.
"""
import datetime as dt
import json
import os
import sys
import time
import warnings

UTC = dt.timezone.utc


def _try(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - we record the failure shape
        return {"error": type(e).__name__, "msg": str(e)[:120]}


def table_parse():
    samples = [
        "2026-01-02T03:04:05Z", "2026-01-02T03:04:05.123456Z", "2026-01-02 03:04:05",
        "2026-01-02", "20260102T030405", "2026-01-02T03:04:05.123456789",
        "2026-W01-1", "2026-01-02T03", "2026-01-02T03:04:05+0800", "2026-01-02T03:04:05+08:00",
        "2026-01-02T03:04:05+08", "2026-02-30T00:00:00", "",
    ]
    out = {"fromisoformat": {}, "strptime": {}}
    for s in samples:
        out["fromisoformat"][s] = _try(lambda s=s: repr(dt.datetime.fromisoformat(s)))
    cases = [
        ("2026-1-2", "%Y-%m-%d"), ("2026-01-02 extra", "%Y-%m-%d"), ("2026-02-30", "%Y-%m-%d"),
        ("2026-13-01", "%Y-%m-%d"), ("23:59:60", "%H:%M:%S"), (" 2026-01-02", "%Y-%m-%d"),
        ("0102", "%m%d"), ("0229", "%m%d"), ("2026-01-02T03:04:05,123", "%Y-%m-%dT%H:%M:%S.%f"),
        ("2026-01-02T03:04:05Z", "%Y-%m-%dT%H:%M:%S%z"),
    ]
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        for s, f in cases:
            out["strptime"]["%r | %s" % (s, f)] = _try(lambda s=s, f=f: repr(dt.datetime.strptime(s, f)))
    out["strptime_warnings"] = sorted({x.category.__name__ for x in w})
    return out


def epoch_boundary():
    """First local minute whose naive .timestamp() succeeds, plus mktime on the same tuple."""
    for i in range(0, 3):
        day = dt.datetime(1970, 1, 1) + dt.timedelta(days=i)
        for h in range(0, 24):
            d = day.replace(hour=h)
            try:
                return {"first_ok": d.isoformat(sep=" "), "ts": d.timestamp(),
                        "mktime_same_tuple": _try(lambda d=d: time.mktime(d.timetuple()))}
            except Exception:
                continue
    return {"first_ok": None}


def table_epoch():
    local_off = dt.datetime.now().astimezone().utcoffset()
    naive = dt.datetime(2027, 1, 1, 0, 0, 0)
    return {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "local_utcoffset_h": local_off.total_seconds() / 3600 if local_off else None,
        "naive_2027_newyear_timestamp": _try(lambda: naive.timestamp()),
        "naive_2027_newyear_as_utc": _try(lambda: dt.datetime.fromtimestamp(naive.timestamp(), UTC).isoformat()),
        "aware_utc_1970_plus_1s": _try(lambda: dt.datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC).timestamp()),
        "naive_1969_12_31": _try(lambda: dt.datetime(1969, 12, 31, 23, 0, 0).timestamp()),
        "naive_9999": _try(lambda: dt.datetime(9999, 12, 31, 23, 0, 0).timestamp()),
        "windows_1970_blind_spot": epoch_boundary(),
        "fromtimestamp_zero": _try(lambda: dt.datetime.fromtimestamp(0).isoformat()),
        "fromtimestamp_zero_utc": _try(lambda: dt.datetime.fromtimestamp(0, UTC).isoformat()),
        "utcnow_warning": _warning_of(lambda: dt.datetime.utcnow()),
        "utcfromtimestamp_warning": _warning_of(lambda: dt.datetime.utcfromtimestamp(0)),
    }


def _warning_of(fn):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        fn()
    return sorted({x.category.__name__ for x in w})


def table_compare():
    naive = dt.datetime(2026, 1, 1)
    aware = dt.datetime(2026, 1, 1, tzinfo=UTC)
    a = dt.datetime.fromisoformat("2026-01-02T10:00:00+08:00")
    b = dt.datetime.fromisoformat("2026-01-02T02:00:00Z")
    la = dt.datetime.fromisoformat("2026-01-02T01:00:00+08:00")   # 2026-01-01T17:00Z
    lb = dt.datetime.fromisoformat("2026-01-01T20:00:00Z")
    return {
        "naive_eq_aware": naive == aware,
        "naive_lt_aware": _try(lambda: naive < aware),
        "naive_sub_aware": _try(lambda: (aware - naive).total_seconds()),
        "sorted_mixed": _try(lambda: [x.isoformat() for x in sorted([naive, aware])]),
        "same_instant_eq": a == b,
        "same_instant_same_hash": hash(a) == hash(b),
        "isoformat_differs": [a.isoformat(), b.isoformat()],
        "lexicographic_order": [la.isoformat(), lb.isoformat()],
        "lex_less_than": la.isoformat() < lb.isoformat(),
        "parsed_less_than": la < lb,
        "date_eq_datetime": dt.date(2026, 1, 1) == dt.datetime(2026, 1, 1),
        "date_lt_datetime": _try(lambda: dt.date(2026, 1, 1) < dt.datetime(2026, 1, 1)),
    }


def table_zone():
    out = {"tzdata_installed": None, "zoneinfo_available": None}
    try:
        import tzdata  # noqa: F401
        out["tzdata_installed"] = getattr(tzdata, "__version__", "?")
    except Exception:  # noqa: BLE001
        out["tzdata_installed"] = False
    try:
        from zoneinfo import ZoneInfo
        ny = ZoneInfo("America/New_York")
        out["zoneinfo_available"] = True
        gap0 = dt.datetime(2026, 3, 8, 2, 30, tzinfo=ny, fold=0)
        gap1 = dt.datetime(2026, 3, 8, 2, 30, tzinfo=ny, fold=1)
        amb0 = dt.datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=0)
        amb1 = dt.datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=1)
        before = dt.datetime(2026, 3, 7, 12, 0, tzinfo=ny)
        after = before + dt.timedelta(days=1)
        out.update({
            "gap_fold0_utc": gap0.astimezone(UTC).isoformat(),
            "gap_fold1_utc": gap1.astimezone(UTC).isoformat(),
            "gap_delta_h": (gap1.timestamp() - gap0.timestamp()) / 3600,
            "ambiguous_fold0_utc": amb0.astimezone(UTC).isoformat(),
            "ambiguous_fold1_utc": amb1.astimezone(UTC).isoformat(),
            "ambiguous_delta_h": (amb1.timestamp() - amb0.timestamp()) / 3600,
            "plus_1_day_wall_h": (after.replace(tzinfo=None) - before.replace(tzinfo=None)).total_seconds() / 3600,
            "plus_1_day_elapsed_h": (after.timestamp() - before.timestamp()) / 3600,
        })
    except Exception as e:  # noqa: BLE001
        out["zoneinfo_available"] = False
        out["error"] = {"type": type(e).__name__, "msg": str(e)[:120]}
    return out


def table_calendar():
    rows = {}
    for d in [dt.date(2026, 1, 1), dt.date(2026, 1, 4), dt.date(2026, 1, 5),
              dt.date(2026, 12, 31), dt.date(2027, 1, 1), dt.date(2027, 1, 4)]:
        rows[d.isoformat()] = {
            "weekday": d.weekday(), "isoweekday": d.isoweekday(),
            "pct_w": d.strftime("%w"), "pct_W": d.strftime("%W"), "pct_U": d.strftime("%U"),
            "pct_V": d.strftime("%V"), "pct_G": d.strftime("%G"), "iso": list(d.isocalendar()),
        }
    return {
        "week_systems": rows,
        "feb28_plus1_2026": (dt.date(2026, 2, 28) + dt.timedelta(days=1)).isoformat(),
        "feb28_plus1_2028": (dt.date(2028, 2, 28) + dt.timedelta(days=1)).isoformat(),
        "jan31_plus_30d": (dt.date(2026, 1, 31) + dt.timedelta(days=30)).isoformat(),
        "jan31_replace_month_2": _try(lambda: dt.date(2026, 1, 31).replace(month=2).isoformat()),
        "monthrange_2026_02": list(dt.date(2026, 2, 1).timetuple()[:2]) and dt.date(2026, 2, 28).day,
        "time_daylight": time.daylight, "time_timezone": time.timezone, "time_tzname": list(time.tzname),
    }


def table_strftime():
    d = dt.datetime(2026, 1, 2, 3, 4, 5)
    return {
        "platform": sys.platform,
        "pct-format": repr(_try(lambda: d.strftime("%-d"))),
        "pct_e": repr(_try(lambda: d.strftime("%e"))),
        "pct_hash_d": repr(_try(lambda: d.strftime("%#d"))),
        "iso": d.isoformat(),
        "pctZ_naive": repr(_try(lambda: d.strftime("%Z%z"))),
    }


def run_all():
    return {"parse": table_parse(), "epoch": table_epoch(), "compare": table_compare(),
            "zone": table_zone(), "calendar": table_calendar(), "strftime": table_strftime()}


def _r(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return e


def selftest():
    checks = []

    def ok(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    p = table_parse()
    iso = p["fromisoformat"]
    ok("parse.iso_week_date_lands_previous_year",
       "2025, 12, 29" in iso["2026-W01-1"], iso["2026-W01-1"])
    ok("parse.nanos_truncate_to_micros",
       "123456" in iso["2026-01-02T03:04:05.123456789"]
       and "999999" not in iso["2026-01-02T03:04:05.123456789"], iso["2026-01-02T03:04:05.123456789"])
    ok("parse.empty_string_raises", "error" in iso[""], iso[""])
    sp = p["strptime"]
    ok("parse.strptime_accepts_unpadded", "2026, 1, 2" in sp["'2026-1-2' | %Y-%m-%d"], sp["'2026-1-2' | %Y-%m-%d"])
    ok("parse.strptime_rejects_trailing", "error" in sp["'2026-01-02 extra' | %Y-%m-%d"])
    ok("parse.strptime_no_year_defaults_1900", "1900, 1, 2" in sp["'0102' | %m%d"], sp["'0102' | %m%d"])
    ok("parse.strptime_leap_day_without_year_fails", "error" in sp["'0229' | %m%d"], sp["'0229' | %m%d"])
    ok("parse.strptime_rejects_comma_fraction",
       "error" in sp["'2026-01-02T03:04:05,123' | %Y-%m-%dT%H:%M:%S.%f"])

    c = table_compare()
    ok("compare.naive_eq_aware_is_silent_false", c["naive_eq_aware"] is False)
    ok("compare.naive_lt_aware_raises", isinstance(c["naive_lt_aware"], dict) and c["naive_lt_aware"]["error"] == "TypeError")
    ok("compare.naive_sub_aware_raises", isinstance(c["naive_sub_aware"], dict) and c["naive_sub_aware"]["error"] == "TypeError")
    ok("compare.sort_mixed_raises", isinstance(c["sorted_mixed"], dict) and c["sorted_mixed"]["error"] == "TypeError")
    ok("compare.same_instant_equal", c["same_instant_eq"] is True)
    ok("compare.same_instant_hash_equal", c["same_instant_same_hash"] is True)
    ok("compare.lexicographic_order_lies", c["lex_less_than"] != c["parsed_less_than"],
       "lex=%s parsed=%s" % (c["lex_less_than"], c["parsed_less_than"]))
    ok("compare.date_lt_datetime_raises", isinstance(c["date_lt_datetime"], dict))

    e = table_epoch()
    off = e["local_utcoffset_h"]
    if isinstance(e["naive_2027_newyear_timestamp"], float) and off is not None:
        expected = dt.datetime(2027, 1, 1, tzinfo=UTC).timestamp() - off * 3600
        ok("epoch.naive_timestamp_uses_local_offset", abs(e["naive_2027_newyear_timestamp"] - expected) < 1,
           "got=%s expected=%s" % (e["naive_2027_newyear_timestamp"], expected))
    ok("epoch.aware_1970_works", e["aware_utc_1970_plus_1s"] == 1.0, str(e["aware_utc_1970_plus_1s"]))
    ok("epoch.utcnow_deprecated_on_312plus",
       ("DeprecationWarning" in e["utcnow_warning"]) == (sys.version_info >= (3, 12)),
       "%s %s" % (e["python"], e["utcnow_warning"]))
    if sys.platform == "win32":
        b = e["windows_1970_blind_spot"]
        ok("epoch.windows_naive_1970_has_blind_spot",
           b.get("first_ok") is not None and b["first_ok"] > "1970-01-01",
           json.dumps(b, ensure_ascii=False))
        ok("epoch.windows_mktime_disagrees_with_timestamp",
           isinstance(e["naive_1969_12_31"], dict), str(e["naive_1969_12_31"]))
    else:
        ok("epoch.posix_pre_epoch_works", e["naive_1969_12_31"] < 0, str(e["naive_1969_12_31"]))

    z = table_zone()
    if z["zoneinfo_available"]:
        ok("zone.gap_fold_differs_by_1h", abs(abs(z["gap_delta_h"]) - 1.0) < 1e-9, str(z["gap_delta_h"]))
        ok("zone.ambiguous_fold_differs_by_1h", abs(z["ambiguous_delta_h"] - 1.0) < 1e-9, str(z["ambiguous_delta_h"]))
        ok("zone.plus_1_day_is_23_elapsed_hours",
           z["plus_1_day_wall_h"] == 24.0 and z["plus_1_day_elapsed_h"] == 23.0,
           "wall=%s elapsed=%s" % (z["plus_1_day_wall_h"], z["plus_1_day_elapsed_h"]))
    else:
        ok("zone.missing_tzdata_is_detected", z.get("error", {}).get("type") == "ZoneInfoNotFoundError",
           json.dumps(z.get("error", {}), ensure_ascii=False))

    cal = table_calendar()
    ws = cal["week_systems"]
    ok("calendar.weekday_monday_zero", ws["2026-01-05"]["weekday"] == 0 and ws["2026-01-05"]["isoweekday"] == 1)
    ok("calendar.pct_w_sunday_zero", ws["2026-01-04"]["pct_w"] == "0")
    ok("calendar.pct_W_disagrees_with_iso_V",
       ws["2026-01-01"]["pct_W"] == "00" and ws["2026-01-01"]["pct_V"] == "01", json.dumps(ws["2026-01-01"]))
    ok("calendar.iso_year_differs_from_calendar_year",
       ws["2027-01-01"]["pct_G"] == "2026" and ws["2027-01-01"]["pct_V"] == "53", json.dumps(ws["2027-01-01"]))
    ok("calendar.leap_day_only_in_leap_year",
       cal["feb28_plus1_2026"] == "2026-03-01" and cal["feb28_plus1_2028"] == "2028-02-29")
    ok("calendar.replace_month_on_month_end_raises",
       isinstance(cal["jan31_replace_month_2"], dict) and cal["jan31_replace_month_2"]["error"] == "ValueError")

    sf = table_strftime()
    if sys.platform == "win32":
        ok("strftime.pct_minus_d_rejected_on_windows", "ValueError" in sf["pct-format"], sf["pct-format"])
        ok("strftime.pct_hash_d_accepted_on_windows", sf["pct_hash_d"] == "'2'", sf["pct_hash_d"])
    else:
        ok("strftime.pct_minus_d_accepted_on_posix", sf["pct-format"] == "'2'", sf["pct-format"])

    passed = sum(1 for _, c, _ in checks if c)
    for name, c, detail in checks:
        print(("PASS " if c else "FAIL ") + name + ("  " + str(detail) if detail else ""))
    print("selftest: %d/%d" % (passed, len(checks)))
    return 0 if passed == len(checks) else 2


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    table = {
        "parse": table_parse, "epoch": table_epoch, "compare": table_compare,
        "zone": table_zone, "calendar": table_calendar, "strftime": table_strftime,
    }
    if cmd == "selftest":
        return selftest()
    if cmd == "all":
        print(json.dumps(run_all(), ensure_ascii=False, indent=2))
        return 0
    if cmd in table:
        print(json.dumps(table[cmd](), ensure_ascii=False, indent=2))
        return 0
    print("unknown subcommand: " + cmd)
    return 1


if __name__ == "__main__":
    sys.exit(main())
