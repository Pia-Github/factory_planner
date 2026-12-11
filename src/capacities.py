"""
capacities.py
=============
Capacity and waiting-time helpers for the weekly production planner.
 
For a given day x (past, today or future) the functions answer: how many hours can a resource or
machine deliver in the ISO week of x, and how many days does a step wait or stay away?
 
Function map
------------
capacity_table(day)                         capacities and waiting times as tables (show / save)
get_planning_info(work_order, operation_seq, date)  one row per step; combines everything below
    get_resource_week_capacities(date)  final hours of the week of resources WITHOUT machine data
        get_resource_capacities(date)       hours of a normal week of these resources
    get_machine_capacities(date)        final hours of the week per machine
        get_machine_closure_factor(date)   capacity factor for weeks with company closure days
    get_subcontract_durations(date)     days a subcontracted step takes, per OPERATION_TYPE
    get_unplanned_resource_times(date)  days a step waits on a resource that is planned by time
week_capacity(...)                          hours per machine a step may use in a week (used by the planner)
    machine_week_cap(...)                   hours of ONE machine in a week
get_closure_factor(closures, year, week)    share of open working days of one week
 
Input tables (loaded in data.py)
--------------------------------
df_2_work_order_to_operation   query 2: one row per step
df_4_z_planning_resource       query 4: planning rows (machine or whole resource)
df_5_z_machine                 query 5: machines with default capacity MAX_CAP_HOURS
df_6_z_machine_weekly_hours    query 6: planned hours per machine and ISO week
df_7_company_closure           query 7: closure periods (START_DATE, END_DATE)
own_capacities                 optional file capacities.xlsx (None if there is none), see below
 
"As-of" principle
-----------------
Every function only uses what was known before the week of the given date, so past dates can
be used for back-testing. A date in the future is treated like today (there is no later data).
 
Own values (optional file capacities.xlsx in the data folder)
-------------------------------------------------------------
If the file exists, its values are used; for everything it does not name, the value is calculated. All, some or
no values can be given. The file has up to four sheets; sheets and rows can be left out, a row with an empty key
or an empty value counts as "not given":
 
    sheet        columns                                      used for
    machines     MACHINE_CODE, YEAR, WEEK, CAPACITY_H         hours of a machine in an ISO week
    resources    RESOURCE_ID, YEAR, WEEK, CAPACITY_H          hours of a resource without machine data in an ISO week
    subcontract  OPERATION_TYPE, YEAR, WEEK, DURATION_DAYS    days a subcontracted step takes
    waiting      RESOURCE_ID, YEAR, WEEK, TIME_DAYS           days a step waits on a resource planned by time
 
An own capacity is the final capacity of that week: closure days do not reduce it further, and it replaces the
planned hours of query 6. A row with empty YEAR and WEEK applies to every week; a row for a week beats it
(also for the days of subcontract and waiting, e.g. 14 instead of 7 days in a week of a trade fair).
Rows that cannot be used (a machine or resource the planner does not plan by capacity) are ignored with a warning.
Machine codes should be text in Excel ("3.10"). capacity_table(save_to=...) writes this format (plus information
columns): keep only the rows you want to fix, because every row in the file counts as an own value.
 
Assumptions (environment variables)
-----------------------------------
The defaults are the constants DEFAULT_* below. They can be replaced without touching the code:
 
    PLANNER_RESOURCE_QUANTILE     quantile of the weekly hours of resources without machines (0.80)
    PLANNER_MACHINE_QUANTILE      quantile of the planned hours of past weeks of a machine (0.50 = median)
    PLANNER_CLOSURE_QUANTILE      quantile for the closure-day factor of machines (0.50 = median)
    PLANNER_SUBCONTRACT_QUANTILE  quantile of the real duration of subcontracted steps (0.75)
    PLANNER_WAITING_QUANTILE      quantile of the waiting time on resources planned by time (0.75)
    PLANNER_SUBCONTRACT_DAYS      if set (e.g. 7): every subcontracted step takes this many days, nothing is measured
    PLANNER_CAPACITY_WEEKS        number of weeks in the table of capacity_table (12)
 
Quantiles are numbers between 0 and 1 (0.8 = 80th percentile). A function argument beats the environment
variable, the environment variable beats the default.
 
Caching
-------
Several helpers are cached because the planner calls them many times for the same week.
After re-reading the raw tables or changing an environment variable call clear_capacity_caches().
"""
import os
from functools import lru_cache
 
import numpy as np
import pandas as pd
from loguru import logger
 
from data import (df_2_work_order_to_operation, df_4_z_planning_resource, df_5_z_machine,
                  df_6_z_machine_weekly_hours, df_7_company_closure, own_capacities)
 
# --------------------------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------------------------
 
# Default assumptions; each one can be replaced by the environment variable named in the comment.
DEFAULT_RESOURCE_QUANTILE = 0.80      # PLANNER_RESOURCE_QUANTILE
DEFAULT_MACHINE_QUANTILE = 0.50       # PLANNER_MACHINE_QUANTILE (0.50 = median)
DEFAULT_CLOSURE_QUANTILE = 0.50       # PLANNER_CLOSURE_QUANTILE (0.50 = median)
DEFAULT_SUBCONTRACT_QUANTILE = 0.75   # PLANNER_SUBCONTRACT_QUANTILE
DEFAULT_WAITING_QUANTILE = 0.75       # PLANNER_WAITING_QUANTILE
DEFAULT_CAPACITY_WEEKS = 12           # PLANNER_CAPACITY_WEEKS
 
# Resources planned by waiting time (calendar days) instead of capacity (README A4 - A6):
# tumbling (402, 412, 413), sandblasting (136, 405, 406, 407, 411), warehouse (140), furnace (137),
# sawing (138) and machines that are not active in the planner (326, 330, 365, 417, 701).
UNPLANNED_RESOURCE_IDS = ("136", "137", "138", "140", "326", "330", "365", "402", "405", "406", "407",
                          "411", "412", "413", "417", "701")
 
# Resources that have machine rows in query 4 but are planned by time, not by capacity (tumbling).
NO_CAPACITY_MACHINE_RESOURCES = {"402"}
 
# Run times above this many hours are treated as data errors.
MAX_RUN_HRS = 500
 
# Duration (days) for subcontracted operation types that have no closed step yet.
FALLBACK_SUBCONTRACT_DAYS = {"E LUCIDATURA": 7.0, "E POLISHING": 7.0}
 
# Sheets of capacities.xlsx: sheet -> (key column, value column, has YEAR and WEEK columns).
_OWN_SHEETS = {
    "machines": ("MACHINE_CODE", "CAPACITY_H", True),
    "resources": ("RESOURCE_ID", "CAPACITY_H", True),
    "subcontract": ("OPERATION_TYPE", "DURATION_DAYS", True),
    "waiting": ("RESOURCE_ID", "TIME_DAYS", True),
}
_WARNED = set()                            # (sheet, key) pairs that were already reported
 
 
# --------------------------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------------------------
 
def _clean_id(s):
    """Normalise IDs to text without whitespace and leading zeros, so '034' and '34' match."""
    return s.astype(str).str.strip().str.lstrip("0")
 
 
def _reference_monday(date=None):
    """
    Monday of the week used as 'now' for an as-of calculation.
    `date` is capped at today (no data exists after today); None means today.
    """
    today = pd.Timestamp.today().normalize()
    ref = today if date is None else min(pd.Timestamp(date).normalize(), today)
    return ref - pd.Timedelta(days=ref.day_of_week)
 
 
_CLOSURE_BOUNDS = {}                         # {"closures": the table, "start": array, "end": array}; one entry
 
 
def _closure_bounds(closures):
    """Start and end of the closure periods as numpy arrays; converted once per table (it is called very often)."""
    if _CLOSURE_BOUNDS.get("closures") is not closures:
        _CLOSURE_BOUNDS.clear()
        _CLOSURE_BOUNDS.update(
            closures=closures,
            start=pd.to_datetime(closures["START_DATE"]).to_numpy(dtype="datetime64[ns]"),
            end=pd.to_datetime(closures["END_DATE"]).to_numpy(dtype="datetime64[ns]"))
    return _CLOSURE_BOUNDS["start"], _CLOSURE_BOUNDS["end"]
 
 
def _closed_days(monday, closures, working_days=5):
    """
    Number of working days (default Monday-Friday) of the week starting at `monday`
    that fall into at least one closure period. Overlapping periods are counted once.
    A period with an empty start or end counts for no day.
    """
    start, end = _closure_bounds(closures)
    first = pd.Timestamp(monday).to_datetime64().astype("datetime64[ns]")
    days = first + np.arange(working_days) * np.timedelta64(1, "D")
    inside = (start[:, None] <= days[None, :]) & (end[:, None] >= days[None, :])
    return int(inside.any(axis=0).sum())
 
 
def _active_planning_rows():
    """Rows of query 4 on which the planners plan today (ACTIVE_PLANNER true), with cleaned RESOURCE_ID."""
    pr = df_4_z_planning_resource.copy()
    pr = pr[pr["ACTIVE_PLANNER"].astype(str).str.lower().isin(["true", "1"])].copy()
    pr["RESOURCE_ID"] = _clean_id(pr["RESOURCE_ID"])
    return pr
 
 
@lru_cache(maxsize=1)
def _steps():
    """
    Query 2 prepared for all capacity and waiting-time calculations (cached, treat as read-only).
 
    Added columns:
      ACTUAL_DAYS  days between the close date of the previous step and this step's close date
                   (same work order); the real throughput time including waiting
      STEP_HOURS   SETUP_HRS + RUN_HRS (missing counts as 0)
      MONDAY       Monday of the ISO week in which the step was closed (NaT if open)
    """
    steps = df_2_work_order_to_operation.copy()
    steps["RESOURCE_ID"] = _clean_id(steps["RESOURCE_ID"])
    steps["OPERATION_CLOSE_DATE"] = pd.to_datetime(steps["OPERATION_CLOSE_DATE"], errors="coerce")
    steps = steps.sort_values(["WORK_ORDER", "OPERATION_SEQ"])
 
    # Days since the previous step of the same work order was closed.
    steps["PREV_CLOSE"] = steps.groupby("WORK_ORDER")["OPERATION_CLOSE_DATE"].shift(1)
    steps["ACTUAL_DAYS"] = (steps["OPERATION_CLOSE_DATE"] - steps["PREV_CLOSE"]).dt.days
 
    # Standard hours and the week in which they were finished.
    steps["STEP_HOURS"] = steps["SETUP_HRS"].fillna(0) + steps["RUN_HRS"].fillna(0)
    close_day = steps["OPERATION_CLOSE_DATE"].dt.normalize()
    steps["MONDAY"] = close_day - pd.to_timedelta(close_day.dt.day_of_week, unit="D")
    return steps
 
 
def _finished(steps):
    """Closed steps with a plausible run time: the basis to measure what a resource really finishes per week."""
    return steps[steps["OPERATION_CLOSE_DATE"].notna() & (steps["RUN_HRS"].fillna(0) <= MAX_RUN_HRS)]
 
 
def clear_capacity_caches():
    """Empty all caches. Call this after the raw tables have been re-read or an environment variable has changed."""
    _steps.cache_clear()
    _step_lookup.cache_clear()
    _week_tables.cache_clear()
    _own_tables.cache_clear()
    _WEEK_CAP.clear()
    _MACHINE_CAP.clear()
    _WARNED.clear()
    _CLOSURE_BOUNDS.clear()
 
 
# --------------------------------------------------------------------------------------------
# Assumptions (environment variables)
# --------------------------------------------------------------------------------------------
 
def _env_float(name, default):
    """Value of the environment variable `name` as a number; `default` if it is not set."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"Environment variable {name} must be a number, got {raw!r}") from None
 
 
def _quantile(argument, env_name, default):
    """Quantile to use: the argument if given, else the environment variable, else the default (0 to 1)."""
    q = argument if argument is not None else _env_float(env_name, default)
    if not 0 <= q <= 1:
        raise ValueError(f"Quantile must be between 0 and 1 (0.8 = 80th percentile), got {q} "
                         f"(argument or {env_name})")
    return q
 
 
def _subcontract_fixed_days():
    """Fixed duration in days for every subcontracted step (PLANNER_SUBCONTRACT_DAYS), None if not set."""
    days = _env_float("PLANNER_SUBCONTRACT_DAYS", None)
    if days is not None and days < 0:
        raise ValueError(f"PLANNER_SUBCONTRACT_DAYS must not be negative, got {days}")
    return days
 
 
def _capacity_weeks(weeks=None):
    """Number of weeks of the capacity table: the argument, else PLANNER_CAPACITY_WEEKS, else the default."""
    n = weeks if weeks is not None else _env_float("PLANNER_CAPACITY_WEEKS", DEFAULT_CAPACITY_WEEKS)
    if n < 1 or n != int(n):
        raise ValueError(f"The number of weeks must be a whole number of at least 1, got {n}")
    return int(n)
 
 
# --------------------------------------------------------------------------------------------
# Own values (optional file capacities.xlsx)
# --------------------------------------------------------------------------------------------
 
@lru_cache(maxsize=1)
def _own_tables():
    """
    The sheets of capacities.xlsx, checked and cleaned: dict {sheet name: DataFrame}; empty if there is no file.
 
    Rows with an empty key or value are dropped (= "not given"). Keys are cleaned like in the other tables.
    Raises:
        ValueError if a sheet lacks columns, has a value that is not a number, has only one of YEAR and WEEK
        filled, or has the same key (and week) twice.
    """
    tables = {}
    if not own_capacities:
        return tables
 
    for name, (key, value, has_week) in _OWN_SHEETS.items():
        if name not in own_capacities:
            continue
        needed = [key] + (["YEAR", "WEEK"] if has_week else []) + [value]
        missing = [c for c in needed if c not in own_capacities[name].columns]
        if missing:
            raise ValueError(f"capacities.xlsx, sheet '{name}': missing columns {missing}")
 
        table = own_capacities[name][needed].dropna(subset=[key, value]).copy()
        table[value] = pd.to_numeric(table[value], errors="raise")
        table[key] = table[key].astype(str).str.strip() if key == "OPERATION_TYPE" else _clean_id(table[key])
        slot = []
        if has_week:
            slot = ["YEAR", "WEEK"]
            for col in slot:
                table[col] = pd.to_numeric(table[col], errors="raise")
            half = table["YEAR"].isna() != table["WEEK"].isna()
            if half.any():
                raise ValueError(f"capacities.xlsx, sheet '{name}': YEAR and WEEK must both be filled or both "
                                 f"empty (see {table.loc[half, key].tolist()})")
        twice = table.loc[table.duplicated([key] + slot, keep=False), key].unique().tolist()
        if twice:
            raise ValueError(f"capacities.xlsx, sheet '{name}': the same key (and week) twice: {twice}")
        tables[name] = table.reset_index(drop=True)
 
    unknown = sorted(set(own_capacities) - set(_OWN_SHEETS))
    if unknown:
        logger.warning(f"capacities.xlsx: sheets {unknown} ignored (known sheets: {list(_OWN_SHEETS)})")
    return tables
 
 
def _own_keys(name):
    """Set of the keys (machine codes, resource IDs, operation types) that an own sheet names."""
    table = _own_tables().get(name)
    return set() if table is None else set(table[_OWN_SHEETS[name][0]])
 
 
def _own_for_week(name, monday):
    """
    Own values of a sheet (all sheets have YEAR and WEEK) that apply in the ISO week of `monday`.
    A row for exactly this week beats a row without week (= every week).
 
    Returns:
        Series, index = key, values = hours or days; empty if there are none.
    """
    table = _own_tables().get(name)
    if table is None or table.empty:
        return pd.Series(dtype=float)
    key, value, _ = _OWN_SHEETS[name]
    iso = monday.isocalendar()
    every = table[table["YEAR"].isna()].set_index(key)[value]
    this = table[(table["YEAR"] == iso.year) & (table["WEEK"] == iso.week)].set_index(key)[value]
    parts = [s for s in (every, this) if len(s)]
    if not parts:
        return pd.Series(dtype=float)
    return pd.concat(parts).groupby(level=0).last()           # last = the row of this week
 
 
def _week_monday(date=None):
    """Monday of the week of `date` (None = today), NOT capped at today: own values may lie in the future."""
    day = pd.Timestamp.today().normalize() if date is None else pd.Timestamp(date).normalize()
    return day - pd.Timedelta(days=day.day_of_week)
 
 
def _warn_once(name, keys, reason):
    """Logs own keys that cannot be used, once per key."""
    new = [k for k in keys if (name, k) not in _WARNED]
    if new:
        _WARNED.update((name, k) for k in new)
        logger.warning(f"capacities.xlsx, sheet '{name}': {reason}: {new}")
 
 
def _with_own_values(calculated, name, monday, allowed=None, reason=""):
    """
    Puts the own values of a sheet (subcontract, waiting) for the week of `monday` over a calculated Series
    (index = key).
 
    Own value available -> it is used (also for keys that were not calculated); not available -> the
    calculated value stays. Keys that are not in `allowed` (None = every key is allowed) are ignored with a warning.
    """
    values = _own_for_week(name, monday)
    if values.empty:
        return calculated
    if allowed is not None:
        _warn_once(name, sorted(k for k in _own_keys(name) if k not in allowed), f"ignored ({reason})")
        values = values[values.index.isin(allowed)]
    if values.empty:
        return calculated
    result = calculated.reindex(calculated.index.union(values.index))
    result.loc[values.index] = values
    return result
 
 
# --------------------------------------------------------------------------------------------
# Closure days
# --------------------------------------------------------------------------------------------
 
def get_closure_factor(closures, year, week, working_days=5):
    """
    Share of the working days of an ISO week that are open.
 
    Args:
        closures:     closure table (query 7) with START_DATE and END_DATE.
        year, week:   ISO year and ISO week number.
        working_days: working days per week (default 5, Monday-Friday).
 
    Returns:
        1.0 = no closure day, 0.0 = closed all week, e.g. 0.8 = one of five days closed.
    """
    monday = pd.to_datetime(f"{year}-W{week:02d}-1", format="%G-W%V-%u")
    return (working_days - _closed_days(monday, closures, working_days)) / working_days
 
 
# --------------------------------------------------------------------------------------------
# Resources without machine data
# --------------------------------------------------------------------------------------------
 
def get_resource_capacities(date=None, months=4, quantile=None, threshold=40,
                            excluded_ids=("402", "136", "406", "407", "140")):
    """
    Weekly capacity (hours of a NORMAL week) of every resource WITHOUT machine data, as known on `date`.
 
    These resources (inspection, clean room, polishing, CMM ...) have no weekly hours in the data;
    their limit is people. Capacity is therefore measured from what they actually finished:
      1. Take the finished standard hours (SETUP_HRS + RUN_HRS) per resource and ISO week of the
         last `months` months before the week of `date`.
      2. Use completed weeks only, and only weeks without any closure day (Mon-Fri).
      3. Capacity = `quantile` of these weekly hours (default 0.80 = 80th percentile). Where this is below
         `threshold` (40 h) the maximum of the window is used instead, because small resources
         work irregularly and a low percentile would understate them.
 
    The result is the capacity of a normal week. The capacity of a given week, with closure days and own
    values, is get_resource_week_capacities.
 
    A resource counts as "without machine data" if none of its active planning rows has a machine
    that exists in query 5. This covers resources without machines and resources whose machines
    are all missing in query 5.
 
    Resources in `excluded_ids` (tumbling, sandblasting, warehouse) are left out: they need
    waiting time, not capacity.
 
    Uses:    df_2, df_4, df_5, df_7
    Args:
        date:         day to calculate for (default today; future dates count as today).
        months:       length of the look-back window in months.
        quantile:     percentile of the weekly hours (None = PLANNER_RESOURCE_QUANTILE or 0.80).
        threshold:    below this many hours the window maximum replaces the percentile.
        excluded_ids: resources that get no capacity.
    Returns:
        Series, index RESOURCE_ID, values = capacity in hours/week.
    """
    quantile = _quantile(quantile, "PLANNER_RESOURCE_QUANTILE", DEFAULT_RESOURCE_QUANTILE)
 
    # Window: completed Mondays between `months` months ago and last week.
    current_monday = _reference_monday(date)
    mondays = pd.date_range(current_monday - pd.DateOffset(months=months),
                            current_monday - pd.Timedelta(weeks=1), freq="W-MON")
 
    # 1) Which resources get their capacity from finished hours?
    pr = _active_planning_rows()
    pr["IN_Q5"] = _clean_id(pr["MACHINE_CODE"]).isin(set(_clean_id(df_5_z_machine["MACHINE_CODE"])))
    in_q5 = pr.groupby("RESOURCE_ID")["IN_Q5"].any()          # True if at least one machine is known
    ids = set(in_q5[~in_q5].index) - set(excluded_ids)
 
    # 2) Finished hours per resource and week; weeks without work count as 0, not as missing.
    finished = _finished(_steps())
    finished = finished[finished["RESOURCE_ID"].isin(ids)]
    per_resource = (finished.groupby(["MONDAY", "RESOURCE_ID"])["STEP_HOURS"].sum()
                    .unstack(fill_value=0)
                    .reindex(index=mondays, columns=sorted(ids), fill_value=0))
 
    # 3) Keep only weeks without any closure day: they show the normal output.
    normal = np.array([_closed_days(m, df_7_company_closure) == 0 for m in per_resource.index], dtype=bool)
    per_resource = per_resource[normal]
 
    # 4) Quantile per resource; small resources (below threshold) use the window maximum.
    q = per_resource.quantile(quantile)
    capacity = q.where(q >= threshold, per_resource.max()).round(1)
    capacity.name = "CAPACITY_H"
    capacity.index.name = "RESOURCE_ID"
    return capacity
 
 
def get_resource_week_capacities(date):
    """
    Final capacity (hours) of every resource WITHOUT machine data in the ISO week of `date`.
 
    Calculated: the capacity of a normal week (get_resource_capacities) times the share of open working days
    of that week (closure days reduce what people deliver).
    Own values (sheet "resources" of capacities.xlsx) replace the calculated capacity of the resources and
    weeks they name; they are not reduced any further. Own values for resources that are not in the result
    (they have machines, are excluded or planned by time) are ignored with a warning.
 
    Uses:    get_resource_capacities, df_7
    Args:
        date: any day of the requested week.
    Returns:
        Series, index RESOURCE_ID, values = capacity in hours of that week.
    """
    monday = pd.Timestamp(date).normalize()
    monday = monday - pd.Timedelta(days=monday.day_of_week)
    iso = monday.isocalendar()
 
    capacity = get_resource_capacities(monday) * get_closure_factor(df_7_company_closure, int(iso.year), int(iso.week))
 
    own = _own_for_week("resources", monday)
    _warn_once("resources", sorted(_own_keys("resources") - set(capacity.index)),
               "ignored (not a resource without machine data, or excluded)")
    own = own[own.index.isin(capacity.index)]
    if len(own):
        capacity.loc[own.index] = own
    capacity.name = "CAPACITY_H"
    capacity.index.name = "RESOURCE_ID"
    return capacity
 
 
# --------------------------------------------------------------------------------------------
# Machines
# --------------------------------------------------------------------------------------------
 
def get_machine_closure_factor(date, months=12, return_table=False, quantile=None):
    """
    Capacity factor of machines for the ISO week of `date` (1.0 = no reduction).
 
    A closure day reduces what machines deliver, but not linearly (some departments work on
    parts of a closure, machines run on). The factor is therefore measured:
        factor(k closed days) = `quantile` of finished hours of weeks with k closed days
                                / `quantile` of finished hours of weeks without closure
    (default quantile 0.50 = median) using completed weeks of the last `months` months before the week of
    `date` and the resources that have machines. Rules:
      - for a k without any week in the data the linear value (5 - k) / 5 is used;
      - without a usable reference (no weeks without closure or no finished hours) the linear
        value is used for every k;
      - more closed days never give more capacity (factors are made non-increasing).
 
    Uses:    df_2, df_4, df_7
    Args:
        date:         any day of the requested week (future dates count as today for the window).
        months:       length of the look-back window in months.
        return_table: True returns the whole table (closed days 0..5 -> factor) instead of one value.
        quantile:     quantile of the weekly hours (None = PLANNER_CLOSURE_QUANTILE or 0.50).
    Returns:
        float factor for the week of `date`, or the factor table if return_table=True.
    """
    quantile = _quantile(quantile, "PLANNER_CLOSURE_QUANTILE", DEFAULT_CLOSURE_QUANTILE)
    date = pd.Timestamp(date).normalize()
 
    # Window: completed Mondays between `months` months ago and last week.
    current_monday = _reference_monday(date)
    mondays = pd.date_range(current_monday - pd.DateOffset(months=months),
                            current_monday - pd.Timedelta(weeks=1), freq="W-MON")
 
    # Finished hours per week of all machine resources.
    active = _active_planning_rows()
    machine_ids = set(active.loc[active["MACHINE_CODE"].notna(), "RESOURCE_ID"]) - NO_CAPACITY_MACHINE_RESOURCES
    finished = _finished(_steps())
    finished = finished[finished["RESOURCE_ID"].isin(machine_ids)]
    weekly = finished.groupby("MONDAY")["STEP_HOURS"].sum().reindex(mondays, fill_value=0)
 
    # Number of closed days of each week, then the factor per number of closed days.
    closed = pd.Series({m: _closed_days(m, df_7_company_closure) for m in mondays})
    reference = weekly[closed == 0].quantile(quantile)         # normal week
    factors = {k: (weekly[closed == k].quantile(quantile) / reference
                   if (closed == k).any() and reference > 0
                   else (5 - k) / 5)
               for k in range(6)}
    table = pd.Series(factors).clip(0, 1).cummin().round(2)   # cummin: more closed days never help
    table.index.name = "CLOSED_DAYS"
    table.name = "FACTOR"
 
    if return_table:
        return table
 
    # Factor of the requested week (uses the requested date, not the capped one).
    monday = date - pd.Timedelta(days=date.day_of_week)
    return float(table.get(_closed_days(monday, df_7_company_closure), 1.0))
 
 
def get_machine_capacities(date, quantile=None):
    """
    Final capacity (hours) of every planned machine in the ISO week of `date`.
 
    Rules, first match wins:
      1. Own value (sheet "machines" of capacities.xlsx) for that week, or for every week. It is the final
         capacity: it is not reduced by closure days.
      2. PLANNED_HOURS of query 6 for that week, if a row exists. Shifts are already included.
      3. Otherwise an estimate:
           `quantile` of PLANNED_HOURS of all past weeks without closure days (default 0.50 = median),
           capped at MAX_CAP_HOURS (query 5),
           no history -> MAX_CAP_HOURS, no MAX_CAP_HOURS either -> NaN,
         multiplied by the measured closure factor of that week (get_machine_closure_factor).
 
    A machine is planned if it has an active row in query 4 and a row in query 5.
    Tumbling (resource 402) is excluded: it is planned by time, not by capacity.
    Own values for machines that are not planned are ignored with a warning.
 
    Uses:    df_4, df_5, df_6, df_7 (and get_machine_closure_factor)
    Args:
        date:     any day of the requested week.
        quantile: quantile of the past weeks (None = PLANNER_MACHINE_QUANTILE or 0.50).
    Returns:
        DataFrame, one row per machine, with the columns
        MONDAY, RESOURCE_ID, MACHINE_ID, MACHINE_CODE, CAPACITY_H and
        SOURCE ('own table', 'planned hours', 'median past', 'max cap' or 'unknown'; 'median past' reads
        'quantile <q> past' if another quantile than 0.5 is used).
    """
    quantile = _quantile(quantile, "PLANNER_MACHINE_QUANTILE", DEFAULT_MACHINE_QUANTILE)
    past_label = "median past" if quantile == 0.5 else f"quantile {quantile:g} past"
    date = pd.Timestamp(date).normalize()
    monday = date - pd.Timedelta(days=date.day_of_week)
 
    # 1) Planned machines linked to their resource: active rows of query 4 with a machine code,
    #    joined to the machine master data of query 5.
    active = _active_planning_rows()
    active = active[active["MACHINE_CODE"].notna()]
    planned = (active.assign(MACHINE_CODE=_clean_id(active["MACHINE_CODE"]))
               [["RESOURCE_ID", "MACHINE_CODE"]].drop_duplicates())
 
    machines = (df_5_z_machine[["ROWID", "MACHINE_CODE", "MAX_CAP_HOURS"]]
                .assign(MACHINE_CODE=lambda x: _clean_id(x["MACHINE_CODE"]))
                .rename(columns={"ROWID": "MACHINE_ID"})
                .merge(planned, on="MACHINE_CODE", how="inner"))
    machines = machines[~machines["RESOURCE_ID"].isin(NO_CAPACITY_MACHINE_RESOURCES)]
 
    # 2) Weekly hours (query 6) with the Monday of each ISO week.
    wk = df_6_z_machine_weekly_hours[["MACHINE_ID", "YEAR", "WEEK", "PLANNED_HOURS"]].copy()
    wk["MONDAY"] = pd.to_datetime(
        wk["YEAR"].astype(int).astype(str) + "-W" + wk["WEEK"].astype(int).astype(str).str.zfill(2) + "-1",
        format="%G-W%V-%u")
    wk = wk.groupby(["MACHINE_ID", "MONDAY"], as_index=False)["PLANNED_HOURS"].sum()
 
    # 3) Planned hours of the requested week.
    this_week = (wk[wk["MONDAY"] == monday]
                 .set_index("MACHINE_ID")["PLANNED_HOURS"].rename("WEEK_HOURS"))
 
    # 4) Quantile of all past weeks without closure days.
    past = wk[wk["MONDAY"] < monday]
    open_weeks = [m for m in past["MONDAY"].unique() if _closed_days(m, df_7_company_closure) == 0]
    median_past = (past[past["MONDAY"].isin(open_weeks)]
                   .groupby("MACHINE_ID")["PLANNED_HOURS"].quantile(quantile).rename("MEDIAN_PAST"))
 
    # 5) Combine. The estimate is the quantile, capped at MAX_CAP_HOURS; without history it is
    #    MAX_CAP_HOURS; if both are missing it stays NaN (np.minimum propagates NaN).
    out = (machines.merge(this_week, on="MACHINE_ID", how="left")
                   .merge(median_past, on="MACHINE_ID", how="left"))
    estimate = np.minimum(out["MEDIAN_PAST"].fillna(out["MAX_CAP_HOURS"]),
                          out["MAX_CAP_HOURS"].fillna(np.inf))
 
    # Planned hours win; otherwise the estimate reduced by the closure factor of the week.
    out["CAPACITY_H"] = out["WEEK_HOURS"].fillna(estimate * get_machine_closure_factor(monday))
    out["SOURCE"] = np.select(
        [out["WEEK_HOURS"].notna(), out["MEDIAN_PAST"].notna(), out["MAX_CAP_HOURS"].notna()],
        ["planned hours", past_label, "max cap"], default="unknown")
    out["MONDAY"] = monday
 
    # 6) Own values win over everything and are final (no closure factor).
    own = _own_for_week("machines", monday)
    mine = out["MACHINE_CODE"].isin(own.index)
    if mine.any():                                      # (an empty assignment is an error in newer pandas)
        out.loc[mine, "CAPACITY_H"] = out.loc[mine, "MACHINE_CODE"].map(own)
        out.loc[mine, "SOURCE"] = "own table"
    _warn_once("machines", sorted(_own_keys("machines") - set(out["MACHINE_CODE"])),
               "ignored (not a planned machine)")
 
    return out[["MONDAY", "RESOURCE_ID", "MACHINE_ID", "MACHINE_CODE", "CAPACITY_H", "SOURCE"]]
 
 
# --------------------------------------------------------------------------------------------
# Waiting times
# --------------------------------------------------------------------------------------------
 
def get_subcontract_durations(date=None, quantile=None, max_days=60, fixed_days=None):
    """
    Days a subcontracted step takes, per OPERATION_TYPE.
 
    The booked RUN value (mostly 5 or 7 days) is not reliable, so the real duration is measured:
    days between the close date of the previous step and the close date of the subcontracted
    step in the same work order, summarised by `quantile` (default 0.75 = a cautious value).
 
    Only steps of the analytic section "Subcontracting", closed before the week of `date`, and
    with a duration of 0 to `max_days` days are used (negative values and extreme outliers are
    treated as errors). Operation types without any closed step get a fallback from
    FALLBACK_SUBCONTRACT_DAYS (E LUCIDATURA and E POLISHING: 7 days) until they have their own value.
 
    Instead of measuring, every subcontracted step can take the same number of days (`fixed_days` or
    PLANNER_SUBCONTRACT_DAYS, e.g. 7). Own values (sheet "subcontract" of capacities.xlsx) replace the value
    of the operation types and weeks they name (the week of `date`), in both cases.
 
    Uses:    df_2
    Args:
        date:       day to calculate for (default today; future dates count as today).
        quantile:   percentile of the actual durations (None = PLANNER_SUBCONTRACT_QUANTILE or 0.75).
        max_days:   longest plausible duration in days.
        fixed_days: fixed duration for all subcontracted steps (None = PLANNER_SUBCONTRACT_DAYS, else measured).
    Returns:
        Series, index OPERATION_TYPE, values = days.
    """
    quantile = _quantile(quantile, "PLANNER_SUBCONTRACT_QUANTILE", DEFAULT_SUBCONTRACT_QUANTILE)
    fixed_days = _subcontract_fixed_days() if fixed_days is None else fixed_days
    steps = _steps()
 
    if fixed_days is not None:
        types = (set(steps.loc[steps["ANALYTIC_SECTION"] == "Subcontracting", "OPERATION_TYPE"].dropna())
                 | set(FALLBACK_SUBCONTRACT_DAYS))
        durations = pd.Series(float(fixed_days), index=pd.Index(sorted(types), name="OPERATION_TYPE"))
    else:
        known = ((steps["ANALYTIC_SECTION"] == "Subcontracting")
                 & steps["ACTUAL_DAYS"].between(0, max_days)
                 & (steps["OPERATION_CLOSE_DATE"] < _reference_monday(date)))      # only what was known then
        durations = steps[known].groupby("OPERATION_TYPE")["ACTUAL_DAYS"].quantile(quantile).round(1)
        for operation_type, days in FALLBACK_SUBCONTRACT_DAYS.items():
            durations.loc[operation_type] = durations.get(operation_type, days)
 
    durations = _with_own_values(durations, "subcontract", _week_monday(date))
    durations.index.name = "OPERATION_TYPE"
    durations.name = "DURATION_DAYS"
    return durations
 
 
def get_unplanned_resource_times(date=None, quantile=None, max_days=60, months=6):
    """
    Waiting time (days) of every resource that is planned by time instead of capacity.
 
    Resources: see UNPLANNED_RESOURCE_IDS (tumbling, sandblasting, warehouse, furnace, sawing and
    machines that are not active in the planner). A step there takes calendar time between the
    step before and the step after it, but does not use capacity that the planner distributes.
 
    Time = `quantile` (default 0.75) of the days between the close date of the previous step
    and the close date of the step, in the same work order, using steps closed in the last
    `months` months before the week of `date`. Durations outside 0 to `max_days` are ignored.
    Own values (sheet "waiting" of capacities.xlsx) replace the time of the resources and weeks they name
    (the week of `date`).
 
    Uses:    df_2
    Args:
        date:     day to calculate for (default today; future dates count as today).
        quantile: percentile of the actual durations (None = PLANNER_WAITING_QUANTILE or 0.75).
        max_days: longest plausible duration in days.
        months:   length of the look-back window in months.
    Returns:
        Series, index RESOURCE_ID, values = days.
    """
    quantile = _quantile(quantile, "PLANNER_WAITING_QUANTILE", DEFAULT_WAITING_QUANTILE)
    current_monday = _reference_monday(date)
    start = current_monday - pd.DateOffset(months=months)
 
    steps = _steps()
    sel = steps[steps["RESOURCE_ID"].isin(UNPLANNED_RESOURCE_IDS)
                & steps["ACTUAL_DAYS"].between(0, max_days)
                & (steps["OPERATION_CLOSE_DATE"] >= start)
                & (steps["OPERATION_CLOSE_DATE"] < current_monday)]
 
    times = sel.groupby("RESOURCE_ID")["ACTUAL_DAYS"].quantile(quantile).round(1)
    times = _with_own_values(times, "waiting", _week_monday(date), allowed=set(UNPLANNED_RESOURCE_IDS),
                             reason="not a resource planned by time")
    times.index.name = "RESOURCE_ID"
    times.name = "TIME_DAYS"
    return times
 
 
# --------------------------------------------------------------------------------------------
# All combined
# --------------------------------------------------------------------------------------------
 
@lru_cache(maxsize=None)
def _step_lookup():
    """
    Lookup table (WORK_ORDER, OPERATION_SEQ) -> (RESOURCE_ID, OPERATION_TYPE, RESOURCE_DESCRIPTION).
    Built once; if a key occurs several times the first row wins.
    """
    ops = df_2_work_order_to_operation
    keys = zip(ops["WORK_ORDER"].astype(str).str.strip(), ops["OPERATION_SEQ"].astype(str).str.strip())
    values = zip(_clean_id(ops["RESOURCE_ID"]), ops["OPERATION_TYPE"], ops["RESOURCE_DESCRIPTION"])
    return dict(reversed(list(zip(keys, values))))       # reversed: later entries are overwritten by earlier ones
 
 
@lru_cache(maxsize=None)
def _week_tables(monday):
    """
    Everything that depends only on the week, calculated once per Monday (the slow part):
    open share of the week, resource capacities of the week, machine capacities summed per resource,
    subcontract durations and unplanned waiting times.
    """
    iso = monday.isocalendar()
    open_share = get_closure_factor(df_7_company_closure, int(iso.year), int(iso.week))
    machine_by_resource = get_machine_capacities(monday).groupby("RESOURCE_ID")["CAPACITY_H"].sum(min_count=1)
    return (open_share,
            get_resource_week_capacities(monday),           # closure days and own values included
            machine_by_resource,                            # closure days and own values included
            get_subcontract_durations(monday),
            get_unplanned_resource_times(monday))
 
 
def get_planning_info(work_order, operation_seq, date):
    """
    Capacities and waiting times that apply to ONE step in the ISO week of `date`.
 
    Which columns are filled depends on the resource of the step:
      resource without machine data -> RESOURCE_CAP
      resource with machines        -> MACHINE_CAP (sum over all its machines)
      subcontracted step            -> Ext_TIME
      resource planned by time      -> RESOURCE_TIME
    Columns that do not apply stay NaN.
 
    Uses:    df_2 (step lookup) and all functions above.
    Args:
        work_order:    WORK_ORDER of the step.
        operation_seq: OPERATION_SEQ of the step.
        date:          any day of the week to look at.
    Returns:
        One-row DataFrame with Date, WORK_ORDER, OPERATION_SEQ, OPERATION_TYPE, RESOURCE_ID,
        RESOURCE_NAME, AVAILABLE_DAYS (open working days), RESOURCE_CAP, MACHINE_CAP,
        Ext_TIME (days) and RESOURCE_TIME (days).
    Raises:
        ValueError if the step does not exist in query 2.
    """
    date = pd.Timestamp(date).normalize()
    monday = date - pd.Timedelta(days=date.day_of_week)
 
    key = (str(work_order).strip(), str(operation_seq).strip())
    if key not in _step_lookup():
        raise ValueError(f"Step not found: {work_order} / {operation_seq}")
    resource_id, operation_type, resource_name = _step_lookup()[key]
 
    open_share, resource_caps, machine_caps, ext_times, resource_times = _week_tables(monday)
 
    return pd.DataFrame([{
        "Date": date, "WORK_ORDER": work_order, "OPERATION_SEQ": operation_seq,
        "OPERATION_TYPE": operation_type, "RESOURCE_ID": resource_id, "RESOURCE_NAME": resource_name,
        "AVAILABLE_DAYS": round(open_share * 5),
        "RESOURCE_CAP": resource_caps.get(resource_id, np.nan),
        "MACHINE_CAP": machine_caps.get(resource_id, np.nan),
        "Ext_TIME": ext_times.get(operation_type, np.nan),
        "RESOURCE_TIME": resource_times.get(resource_id, np.nan),
    }])
 
 
_WEEK_CAP = {}                                  # {(RESOURCE, Monday of the week): weekly capacity of the resource}
 
 
def _resource_week_cap(resource, work_order, seq, date):
    """
    Weekly capacity (hours, whole resource) of a resource in the week of `date`, from get_planning_info.
    Resource capacity if there is one, otherwise machine capacity. Cached per resource and week; call
    clear_capacity_caches() if the capacity tables change.
    """
    day = pd.Timestamp(date).normalize()
    k = (resource, day - pd.Timedelta(days=day.weekday()))
    if k not in _WEEK_CAP:
        info = get_planning_info(work_order, seq, day).iloc[0]
        _WEEK_CAP[k] = info["RESOURCE_CAP"] if pd.notna(info["RESOURCE_CAP"]) else info["MACHINE_CAP"]
    return _WEEK_CAP[k]
 
 
_MACHINE_CAP = {}                  # {Monday: {(RESOURCE, MACHINE_CODE): weekly hours}}; cleared by clear_capacity_caches()
 
 
def machine_week_cap(resource, code, day):
    """
    Weekly hours of ONE machine in the ISO week of `day` (query 6, see get_machine_capacities).
 
    Args:
        resource: RESOURCE of the step (text without leading zeros).
        code:     MACHINE_CODE of the machine; None / NaN (no named machine) gives NaN.
        day:      any day of the week.
    Returns:
        Hours of the machine in that week (0 = machine does not work that week); NaN if the machine has no row
        in get_machine_capacities or its capacity is unknown. Cached per week.
    """
    if code is None or pd.isna(code):
        return np.nan
    day = pd.Timestamp(day).normalize()
    monday = day - pd.Timedelta(days=day.weekday())
    if monday not in _MACHINE_CAP:
        caps = get_machine_capacities(monday)
        _MACHINE_CAP[monday] = dict(zip(zip(caps["RESOURCE_ID"], caps["MACHINE_CODE"]), caps["CAPACITY_H"]))
    return _MACHINE_CAP[monday].get((str(resource), str(code).strip().lstrip("0")), np.nan)
 
 
def week_capacity(resource, code, work_order, seq, day, n_machines):
    """
    Weekly hours (per machine) that a step may use in the week of `day`.
 
    The machine's own hours (machine_week_cap) if known; otherwise the average of the resource: weekly capacity of
    the resource (_resource_week_cap) divided by n_machines (at least 1).
 
    Args:
        resource, code:     RESOURCE and MACHINE_CODE (code None = no named machine).
        work_order, seq:    any step of the resource (needed for the resource capacity).
        day:                any day of the week.
        n_machines:         number of machines of the resource.
    Returns:
        Hours (float, may be NaN if nothing is known).
    """
    own = machine_week_cap(resource, code, day)
    if pd.notna(own):
        return own
    return _resource_week_cap(resource, work_order, seq, day) / max(int(n_machines), 1)
 
 
# --------------------------------------------------------------------------------------------
# Overview: show / save
# --------------------------------------------------------------------------------------------
 
def capacity_table(day=None, weeks=None, show=False, save_to=None):
    """
    Capacities and waiting times as tables, with the information where each value comes from.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    Own values from capacities.xlsx are used if the file exists in the data folder (see the module docstring).
 
    Args:
        day:     any day of the first week (default today).
        weeks:   number of weeks of the capacity tables, starting with the week of `day`
                 (None = PLANNER_CAPACITY_WEEKS or 12).
        show:    True = print the tables.
        save_to: path of an Excel file; one sheet per table (machines, resources, subcontract, waiting).
                 The file can be edited (keep only the rows to fix) and put into the data folder as capacities.xlsx.
    Returns:
        dict {"machines", "resources", "subcontract", "waiting": DataFrame}. Every table has one row per key and
        week (hours or days); the column SOURCE tells whether a value comes from the own table, was calculated,
        or (subcontract only) is the fixed number of days.
    """
    weeks = _capacity_weeks(weeks)
    day = pd.Timestamp.today().normalize() if day is None else pd.Timestamp(day).normalize()
    first_monday = day - pd.Timedelta(days=day.day_of_week)
 
    machine_rows, resource_rows, sub_rows, wait_rows = [], [], [], []
    fixed = "fixed days" if _subcontract_fixed_days() is not None else "calculated"
    for i in range(weeks):
        monday = first_monday + pd.Timedelta(weeks=i)
        iso = monday.isocalendar()
        week = {"YEAR": int(iso.year), "WEEK": int(iso.week)}
 
        machine_rows.append(get_machine_capacities(monday).assign(**week))
 
        resource = get_resource_week_capacities(monday).reset_index().assign(**week)
        own = _own_for_week("resources", monday)
        resource["SOURCE"] = ["own table" if r in own.index else "calculated" for r in resource["RESOURCE_ID"]]
        resource_rows.append(resource)
 
        for rows, series, name, label in ((sub_rows, get_subcontract_durations(monday), "subcontract", fixed),
                                          (wait_rows, get_unplanned_resource_times(monday), "waiting", "calculated")):
            own_keys = set(_own_for_week(name, monday).index)
            table = series.reset_index().assign(**week)
            table["SOURCE"] = ["own table" if k in own_keys else label for k in table.iloc[:, 0]]
            rows.append(table)
 
    machines = pd.concat(machine_rows, ignore_index=True)[
        ["MACHINE_CODE", "RESOURCE_ID", "YEAR", "WEEK", "CAPACITY_H", "SOURCE"]]
    resources = pd.concat(resource_rows, ignore_index=True)[
        ["RESOURCE_ID", "YEAR", "WEEK", "CAPACITY_H", "SOURCE"]]
 
    subcontract = pd.concat(sub_rows, ignore_index=True)[["OPERATION_TYPE", "YEAR", "WEEK", "DURATION_DAYS", "SOURCE"]]
    waiting = pd.concat(wait_rows, ignore_index=True)[["RESOURCE_ID", "YEAR", "WEEK", "TIME_DAYS", "SOURCE"]]
    tables = {"machines": machines, "resources": resources, "subcontract": subcontract, "waiting": waiting}
 
    print(f"{weeks} weeks from {first_monday.date()}: {machines['MACHINE_CODE'].nunique()} machines, "
          f"{resources['RESOURCE_ID'].nunique()} resources, {subcontract['OPERATION_TYPE'].nunique()} subcontract types, "
          f"{waiting['RESOURCE_ID'].nunique()} waiting resources")
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            for name, table in tables.items():
                print(f"\n--- {name} ---")
                print(table)
    if save_to is not None:
        with pd.ExcelWriter(save_to) as writer:
            for name, table in tables.items():
                table.to_excel(writer, sheet_name=name, index=False)
        print(f"saved: {save_to}")
    return tables
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the capacities and waiting times.")
    parser.add_argument("--day", default=None, help="any day of the first week, e.g. 2026-11-02 (default: today)")
    parser.add_argument("--show", action="store_true", help="print the tables")
    parser.add_argument("--save-to", default=None, help="save the tables as an Excel file (one sheet per table)")
    args = parser.parse_args()
 
    capacity_table(args.day, show=args.show, save_to=args.save_to)