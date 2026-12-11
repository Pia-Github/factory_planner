"""
step_timing.py
==============
Splits steps that do not fit into the rest of the week over several consecutive weeks, and estimates the date on
which the resource is free again after a step.
 
Function map
------------
split_steps(df)      one row per piece of a step (used by the iterative planner, after assign)
add_date_after(df)   adds DATE_AFTER: the date on which the resource is free again after the step
 
Both read no table by itself and have no settings; the capacities come from capacities.py
(machine_week_cap, get_planning_info). The human planner cannot change anything here.
"""
import numpy as np
import pandas as pd
 
from capacities import get_planning_info, machine_week_cap
 
 
def split_steps(df, max_weeks=104):
    """
    Splits steps that do not fit into the rest of the week over several consecutive weeks.
 
    A step is placed on its machine from PLANNING_DATE on. It takes the hours that are left in the week
    (CAP_BEFORE); the rest goes to the following week(s), one row (piece) per week, always directly on
    Monday of the next week with capacity - nothing else can be planned between the pieces. If a week has no
    capacity left (CAP_BEFORE <= 0), the step - split or not - starts in the next week with capacity.
    If the capacity is unknown (NaN), the step is not split (as before).
    The capacity of a following week is the one of the machine of the row (machine_week_cap); if that is unknown
    the average of the resource.
 
    Per piece:
      PLANNING_DATE  start of the piece (Monday for every piece after the first)
      CAPACITY_H     capacity of the week of the piece (hours of the machine)
      CAP_BEFORE / CAP_AFTER  capacity left before / after the piece
      TOTAL_HRS      hours of the piece (not of the whole step; for a started step only the remaining hours)
      PIECE_QTY      quantity of the piece: the pieces still to make (END_QTY - DONE_QTY) spread in proportion
                     to the run hours (the setup at the start of the step produces nothing; whole numbers, the
                     last piece gets the rest, so the pieces add up to END_QTY - DONE_QTY)
      QTY_ADJUSTMENT END_QTY - PIECE_QTY: the pieces that are not in this row (made before, or left for
                     later); 0 for an unstarted step in one row
      SPLIT_PART     1, 2, 3 ... (1 for a step in one row)
 
    Uses:    columns RESOURCE, MACHINE, RESOURCE_ROWID, N_MACHINES, WORKORDER_BASE_ID, SEQUENCE_NO, PLANNING_DATE,
             CAPACITY_H, CAP_BEFORE, TOTAL_HRS, SETUP_HRS (remaining), END_QTY, DONE_QTY (optional, default 0);
             machine_week_cap, get_planning_info (RESOURCE_CAP, MACHINE_CAP).
    Args:
        df:        steps of one iteration, one row per machine (after assign; for iteration 1 the reduced
                   first steps with PLANNING_DATE and CAP_BEFORE set).
        max_weeks: safety limit; after that many weeks without capacity the rest goes into one piece.
    Returns:
        DataFrame with one row per piece, rows of a step directly after each other. New columns:
        MACHINE_IDX (machine of the resource, 0, 1 ... - set here if it is missing), SPLIT_PART, PIECE_QTY.
    """
    if df.empty:                              # nothing to split in this round
        return df.assign(SPLIT_PART=pd.Series(dtype="int64"),
                         PIECE_QTY=pd.Series(dtype="float64"),
                         QTY_ADJUSTMENT=pd.Series(dtype="float64")).copy()
 
    cap_cache = {}
 
    def week_cap(r, monday):
        """Capacity (hours per machine) of the week that starts on `monday`; 0 if none is found."""
        machine = r["MACHINE"] if "MACHINE" in r.index else None
        k = (r["RESOURCE"], str(machine), monday)
        if k not in cap_cache:
            cap = machine_week_cap(r["RESOURCE"], machine, monday)          # own hours of the machine
            if pd.isna(cap):                                                # unknown: average of the resource
                try:
                    info = get_planning_info(r["WORKORDER_BASE_ID"], r["SEQUENCE_NO"], monday).iloc[0]
                    cap = info["RESOURCE_CAP"] if pd.notna(info["RESOURCE_CAP"]) else info["MACHINE_CAP"]
                    cap = 0.0 if pd.isna(cap) else cap / max(int(r["N_MACHINES"]), 1)
                except (IndexError, KeyError):
                    cap = 0.0
            cap_cache[k] = cap
        return cap_cache[k]
 
    work = df.copy()
    if "MACHINE_IDX" not in work.columns:                       # iteration 1: machines in order of the rows
        work["MACHINE_IDX"] = work.groupby("RESOURCE_ROWID", sort=False).cumcount()
 
    rows = []
    for _, r in work.iterrows():
        start = pd.Timestamp(r["PLANNING_DATE"]).normalize()
        total = 0.0 if pd.isna(r["TOTAL_HRS"]) else float(r["TOTAL_HRS"])
        cap_week, cap_avail = r["CAPACITY_H"], r["CAP_BEFORE"]
 
        parts = []                                              # (start, week capacity, cap before, hours)
        if pd.isna(cap_week) or pd.isna(cap_avail):
            parts.append((start, cap_week, cap_avail, total))
        else:
            monday = start - pd.Timedelta(days=start.weekday())
            left, weeks = total, 0
            while True:
                if cap_avail <= 0 and weeks < max_weeks:        # week is full / has no capacity
                    monday += pd.Timedelta(weeks=1)
                    weeks += 1
                    start, cap_week = monday, week_cap(r, monday)
                    cap_avail = cap_week
                    continue
                take = left if (cap_avail <= 0 or left <= cap_avail + 1e-9) else cap_avail
                parts.append((start, cap_week, cap_avail, take))
                left -= take
                if left <= 1e-9:
                    break
                monday += pd.Timedelta(weeks=1)                 # rest goes to the next week
                weeks += 1
                start, cap_week = monday, week_cap(r, monday)
                cap_avail = cap_week
 
        # Quantity per piece: only the pieces still to make are spread; only the run hours produce pieces, the
        # setup (at the start of the step) does not. Cumulative rounding keeps the sum exact.
        end_qty = r["END_QTY"]
        done_qty = r["DONE_QTY"] if "DONE_QTY" in r.index and pd.notna(r["DONE_QTY"]) else 0.0
        left_qty = end_qty - done_qty
        if len(parts) == 1:
            qtys = [left_qty]
        else:
            hours = np.array([p[3] for p in parts], dtype=float)
            setup = min(0.0 if pd.isna(r["SETUP_HRS"]) else float(r["SETUP_HRS"]), total)
            run = total - setup
            cum_hours = np.cumsum(hours)
            if run > 1e-9:
                produced = np.clip(cum_hours - setup, 0.0, run)         # run hours finished after each piece
                cum = np.floor(left_qty * produced / run + 0.5)
            else:                                                       # no run hours: by total hours
                cum = np.floor(left_qty * cum_hours / total + 0.5)
            cum[-1] = left_qty
            qtys = np.diff(np.r_[0.0, cum])
 
        for i, (s, cw, ca, h) in enumerate(parts):
            row = r.copy()
            row["PLANNING_DATE"], row["CAPACITY_H"], row["CAP_BEFORE"] = s, cw, ca
            row["TOTAL_HRS"], row["CAP_AFTER"] = h, ca - h
            row["SPLIT_PART"], row["PIECE_QTY"] = i + 1, qtys[i]
            row["QTY_ADJUSTMENT"] = end_qty - qtys[i]                   # pieces not in this row
            rows.append(row)
 
    out = pd.DataFrame(rows).reset_index(drop=True).infer_objects()
    for c in ["CAPACITY_H", "CAP_BEFORE", "CAP_AFTER", "TOTAL_HRS", "PIECE_QTY", "QTY_ADJUSTMENT"]:
        out[c] = pd.to_numeric(out[c])
    out["QTY_ADJUSTMENT"] = out["QTY_ADJUSTMENT"].fillna(0)     # END_QTY missing -> no adjustment
    out["PLANNING_DATE"] = pd.to_datetime(out["PLANNING_DATE"])
    return out
 
 
def add_date_after(df):
    """
    Adds the column DATE_AFTER: estimated date on which the resource is free again after the step.
 
    The weekly capacity of the resource is spread over 5 working days (Monday-Friday):
      hours per day = CAPACITY_H / 5
      DATE_AFTER    = PLANNING_DATE + floor(TOTAL_HRS / hours per day) WORKING days
    Examples (PLANNING_DATE Tuesday 10.11., 10 hours per day):
      TOTAL_HRS = 5   ->  10.11.   (less than one day: the same day)
      TOTAL_HRS = 15  ->  11.11.
      TOTAL_HRS = 23  ->  12.11.
    Weekends are skipped. If CAPACITY_H is missing (NaN) or not positive (0), no capacity is known and
    DATE_AFTER = PLANNING_DATE. Company closures are not considered.
 
    Uses:    columns CAPACITY_H, TOTAL_HRS and PLANNING_DATE of df.
    Args:
        df: DataFrame with the columns CAPACITY_H, TOTAL_HRS and PLANNING_DATE.
    Returns:
        Copy of df with the additional column DATE_AFTER (datetime64) at the end.
        An existing DATE_AFTER is replaced.
    """
    out = df.drop(columns="DATE_AFTER", errors="ignore")
    start = pd.to_datetime(out["PLANNING_DATE"])
 
    hours_per_day = out["CAPACITY_H"] / 5
    valid = hours_per_day > 0                                           # False for NaN, 0 and negative values
    days = np.floor(out["TOTAL_HRS"].where(valid) / hours_per_day.where(valid)).fillna(0).astype(int)
 
    # Working days after the start; 0 days keeps the start date itself (even on a weekend).
    start_d = start.to_numpy().astype("datetime64[D]")
    end = np.busday_offset(start_d, days.to_numpy(), roll="forward")
    end = np.where(days.to_numpy() == 0, start_d, end)
 
    out["DATE_AFTER"] = pd.Series(pd.to_datetime(end), index=out.index).where(valid, start)
    return out