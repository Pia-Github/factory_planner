import pandas as pd
from functools import lru_cache
from data import df_1_order_to_work_order, df_2_work_order_to_operation, df_10_labor_ticket, own_open_steps
 
# ## Active orders 
"""
active_orders.py
================
Helper functions that answer one question: "Which production steps are still open on day x?"
 
Required input tables (notebook globals, loaded with pd.read_excel)
-------------------------------------------------------------------
df_1_order_to_work_order        query 1:  one row per work order
df_2_work_order_to_operation    query 2:  one row per step of a work order
df_10_labor_ticket              query 10: one row per labour ticket (a person or a machine booking time)
"""
 
# A step is identified by its work order and its sequence number within that work order.
STEP_KEYS = ["WORK_ORDER", "OPERATION_SEQ"]
 
# Columns kept in the master table (everything else from queries 1, 2 and 10 is not needed here).
MASTER_COLUMNS = [
    # identification
    "WORK_ORDER", "OPERATION_SEQ", "OPERATION_TYPE", "MACHINE_CODE",
    # dates
    "WO_CREATE_DATE", "WO_DESIRED_WANT_DATE", "OPERATION_CLOSE_DATE",
    # status
    "OPERATION_STATUS", "WO_STATUS",
    # resource
    "RESOURCE_ID",
    # planned time and quantity
    "SETUP_HRS", "RUN", "RUN_HRS",
    # priority
    "WO_PURPOSE",
    # booked time and quantity (from the labour tickets)
    "HOURS_MACHINE_R", "HOURS_MACHINE_S", "HOURS_PERSON_R", "HOURS_PERSON_S",
    "FIRST_CLOCK_IN", "LAST_CLOCK_OUT",
]
 
# Columns that must be real datetimes so that date comparisons work.
DATE_COLUMNS = ["WO_CREATE_DATE", "WO_DESIRED_WANT_DATE", "OPERATION_CLOSE_DATE",
                "FIRST_CLOCK_IN", "LAST_CLOCK_OUT"]
 
# Columns of the open-steps table (master columns plus the columns that open_steps adds).
OPEN_STEPS_COLUMNS = MASTER_COLUMNS + ["IS_EXTERNAL", "PLANNED_H", "BOOKED_PERSON_H", "BOOKED_MACHINE_H",
                                       "BOOKED_H", "IS_OPEN", "REMAINING_H"]
 
def summarise_labor_tickets():
    """
    Aggregate the labour tickets (query 10) to ONE row per step.
 
    Why: a step has several tickets (setup and run, person and machine, several shifts).
    Merging the raw tickets onto the steps would multiply the step rows and duplicate
    SETUP_HRS / RUN_HRS, so the tickets are summarised first.
 
    Uses:    df_10_labor_ticket
    Returns: DataFrame with one row per (WORK_ORDER, OPERATION_SEQ) and the columns
             - HOURS_/GOOD_QTY_/BAD_QTY_ + <PERSON|MACHINE> + <R|S|I>
               (sums by who booked and ticket type: R run, S setup, I indirect)
             - FIRST_CLOCK_IN, LAST_CLOCK_OUT   first clock-in and last clock-out of the step
             - N_TICKETS, N_PERSONS             number of tickets and of distinct employees
             - MACHINE_CODE                     first machine code booked on the step
    """
    # Bring the ticket keys into the same format as in query 2.
    t = df_10_labor_ticket.copy()
    t["WORK_ORDER"] = t["WORK_ORDER"].astype(str).str.strip()
    t["OPERATION_SEQ"] = pd.to_numeric(t["OPERATION_SEQ"], errors="coerce")
 
    def pivot(value, prefix):
        # One column per (booked by, ticket type); person and machine hours stay separate
        # because they record the same working time twice and must never be added together.
        p = t.pivot_table(index=STEP_KEYS, columns=["BOOKED_BY", "TICKET_TYPE"],
                          values=value, aggfunc="sum")
        p.columns = [f"{prefix}_{who}_{typ}".upper() for who, typ in p.columns]
        return p
 
    booked = [pivot(value, prefix) for value, prefix in
              [("HOURS_WORKED", "hours"), ("GOOD_QTY", "good_qty"), ("BAD_QTY", "bad_qty")]]
 
    # Timing, counts and machine per step.
    times = t.groupby(STEP_KEYS).agg(FIRST_CLOCK_IN=("CLOCK_IN", "min"),
                                     LAST_CLOCK_OUT=("CLOCK_OUT", "max"),
                                     N_TICKETS=("TRANSACTION_ID", "size"),
                                     N_PERSONS=("EMPLOYEE_ID", "nunique"),
                                     MACHINE_CODE=("MACHINE_CODE", "first"))
 
    return booked[0].join(booked[1:] + [times], how="outer").reset_index()
 
 
@lru_cache(maxsize=1)
def _load_master_df():
    """
    Build the master table: one row per work-order step with everything needed to decide
    whether the step is open, how long it takes and how much of it is already booked.
 
    Uses:    df_1_order_to_work_order, df_2_work_order_to_operation, df_10_labor_ticket
    Returns: DataFrame with the columns in MASTER_COLUMNS plus these derived columns:
             - IS_EXTERNAL       True for subcontracted steps (OPERATION_TYPE starts with "E")
             - PLANNED_H         planned hours = SETUP_HRS + RUN_HRS (missing counts as 0)
             - BOOKED_PERSON_H   hours booked by people (setup + run)
             - BOOKED_MACHINE_H  hours booked by machines (setup + run)
             - BOOKED_H          booked hours of the step: person hours, else machine hours
 
    The result is cached: the table is built on the first call and reused afterwards.
    After re-reading the raw tables, call _load_master_df.cache_clear() to rebuild it.
    Treat the returned table as read-only (it is shared); work on a copy if you need to change it.
    """
    # 1) Steps (query 2) + work-order data (query 1) + ticket summary (query 10).
    #    validate="many_to_one" guarantees that the merge never duplicates a step.
    steps = (df_2_work_order_to_operation
             .merge(df_1_order_to_work_order, on="WORK_ORDER", how="left")
             .merge(summarise_labor_tickets(), on=STEP_KEYS, how="left", validate="many_to_one"))
 
    # 2) Keep only the relevant columns and make the dates real datetimes.
    master = steps[MASTER_COLUMNS].copy()
    for col in DATE_COLUMNS:
        master[col] = pd.to_datetime(master[col], errors="coerce")
    master["OPERATION_CLOSE_DATE"] = master["OPERATION_CLOSE_DATE"].dt.normalize()   # day only, no time of day
 
    # 3) Derived columns.
    master["IS_EXTERNAL"] = master["OPERATION_TYPE"].astype(str).str.startswith("E")
    master["PLANNED_H"] = master["SETUP_HRS"].fillna(0) + master["RUN_HRS"].fillna(0)
    master["BOOKED_PERSON_H"] = master[["HOURS_PERSON_S", "HOURS_PERSON_R"]].sum(axis=1, min_count=1)
    master["BOOKED_MACHINE_H"] = master[["HOURS_MACHINE_S", "HOURS_MACHINE_R"]].sum(axis=1, min_count=1)
    master["BOOKED_H"] = master["BOOKED_PERSON_H"].fillna(master["BOOKED_MACHINE_H"])   # never person + machine
    return master
 
@lru_cache(maxsize=1)
def data_stand():
    """
    Day the data stands for: the latest close, creation or labour ticket date in the data (no time of day).
    The status columns (C / R / F) describe this day. From here on a closed step is a step with status C.
    """
    m = _load_master_df()
    latest = [m["OPERATION_CLOSE_DATE"].max(), m["WO_CREATE_DATE"].max(), m["LAST_CLOCK_OUT"].max()]
    return max(pd.Timestamp(x) for x in latest if pd.notna(x)).normalize()
 
# --------------------------------------------------------------------------------------------
# Simulation (used by the iterative planner)
# --------------------------------------------------------------------------------------------
 
# Inactive = build_master_df() returns the real table. "cache" holds the simulated master table until
# the simulation changes.
_SIMULATION = {"active": False, "date": None, "closes": {}, "cache": None}
 
 
@lru_cache(maxsize=1)
def _step_keys():
    """'WORK_ORDER|OPERATION_SEQ' of every master row (built once)."""
    master = _load_master_df()
    return master["WORK_ORDER"].astype(str) + "|" + master["OPERATION_SEQ"].astype("Int64").astype(str)
 
 
def build_master_df():
    """
    Master table. In a simulation (start_simulation) the close dates are the simulated ones: real close dates
    after the planning date are masked, planned steps get their simulated close date. The simulated table is
    built once per change of the simulation and then reused - do not change the returned table in place.
    """
    master = _load_master_df()
    if not _SIMULATION["active"]:
        return master
    if _SIMULATION["cache"] is None:
        out = master.copy()
        close = out["OPERATION_CLOSE_DATE"]
        simulated = pd.to_datetime(_step_keys().map(_SIMULATION["closes"]))
        out["OPERATION_CLOSE_DATE"] = simulated.combine_first(close.where(close <= _SIMULATION["date"]))
        _SIMULATION["cache"] = out
    return _SIMULATION["cache"]
 
 
def start_simulation(planning_date):
    """Starts a simulation for the given planning date; removes all earlier simulated close dates."""
    _SIMULATION.update(active=True, date=pd.Timestamp(planning_date).normalize(), closes={}, cache=None)
 
 
def add_simulated_closes(steps, close_dates):
    """
    Registers simulated close dates.
    Args:
        steps:       DataFrame with WORKORDER_BASE_ID and SEQUENCE_NO (text).
        close_dates: Series with the simulated close date (DATE_AFTER) of each step, same index as steps.
    """
    for wo, seq, d in zip(steps["WORKORDER_BASE_ID"], steps["SEQUENCE_NO"], close_dates):
        _SIMULATION["closes"][f"{wo}|{seq}"] = pd.Timestamp(d)
    _SIMULATION["cache"] = None                       # the simulated master table has to be rebuilt
 
 
def stop_simulation():
    """Ends the simulation: build_master_df() returns the real table again."""
    _SIMULATION.update(active=False, date=None, closes={}, cache=None)
 
def load_open_steps(source):
    """
    Takes an own open-steps table and checks that it has the format of the table open_steps creates.
 
    Args:
        source: DataFrame or path to an Excel file (e.g. one saved with open_steps(..., save_to=...)).
    Returns:
        DataFrame with real datetime columns (DATE_COLUMNS).
    Raises:
        ValueError if columns of OPEN_STEPS_COLUMNS are missing.
    """
    d = source.copy() if isinstance(source, pd.DataFrame) else pd.read_excel(source)
    missing = [c for c in OPEN_STEPS_COLUMNS if c not in d.columns]
    if missing:
        raise ValueError(f"Own open-steps table: missing columns {missing}")
    for col in DATE_COLUMNS:
        d[col] = pd.to_datetime(d[col], errors="coerce")
    return d
 
 
def open_steps(day, use_status=None, show=False, save_to=None):
    """
    Return all steps that are still open on day x, with their remaining hours.
 
    The master table is built automatically on the first call (build_master_df) and cached.
 
    Rules
    -----
    1. The work order exists on day x:           WO_CREATE_DATE <= day
    2. The step is not closed on day x:          OPERATION_CLOSE_DATE is empty or after day
    3. (today or later only) work order and step have status R (released) or F (firmed)
 
    Rule 3 is skipped for past days: the status describes the state of today, so for a past
    day it would wrongly remove steps that were open then but are closed now.
 
    Own table: if the file open_steps.xlsx exists in the data folder (loaded in data.py as own_open_steps),
    this table is used as it is (no rules applied) instead of building one. It must have the columns of
    OPEN_STEPS_COLUMNS (see load_open_steps). Without the file the table is built.
 
    Nothing is shown or saved unless the user asks for it (show, save_to).
 
    Args:
        day:        the day x (anything pd.Timestamp understands).
        use_status: True / False forces rule 3 on / off. Default (None): on if day >= today.
        show:       True = print the table.
        save_to:    path of an Excel file; the table is saved there (without index). Default None = no file.
 
    Returns:
        Copy of the open rows of the master table with the additional columns
        - IS_OPEN      always True (kept for transparency)
        - REMAINING_H  PLANNED_H - BOOKED_H, never below 0
        A one-line summary is printed (open steps, steps to plan, work orders).
    """
    day = pd.Timestamp(day).normalize()
 
    if own_open_steps is not None:
        d = load_open_steps(own_open_steps)
        print(f"{day.date()}: own open-steps table used, {len(d)} steps in {d['WORK_ORDER'].nunique()} work orders")
    else:
        master_df = build_master_df()          # built once, then taken from the cache
 
        if use_status is None:
            use_status = day >= data_stand()
 
        # Rules 1 and 2: created by day x and not closed by day x.
        d = master_df[master_df["WO_CREATE_DATE"] <= day].copy()
        d["IS_OPEN"] = d["OPERATION_CLOSE_DATE"].isna() | (d["OPERATION_CLOSE_DATE"] > day)
        d = d[d["IS_OPEN"]]
        n_open = len(d)
 
        # Rule 3: status filter of the output specification.
        if use_status:
            d = d[d["WO_STATUS"].isin(["R", "F"]) & d["OPERATION_STATUS"].isin(["R", "F"])]
        d = d.copy()
 
        # Hours still to do: what was planned minus what is already booked.
        d["REMAINING_H"] = (d["PLANNED_H"] - d["BOOKED_H"].fillna(0)).clip(lower=0)
 
        print(f"{day.date()}: {n_open} open steps, {len(d)} to plan in {d['WORK_ORDER'].nunique()} work orders")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(d)
    if save_to is not None:
        d.to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return d
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the open steps of a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    args = parser.parse_args()
 
    open_steps(args.day, show=args.show, save_to=args.save_to)