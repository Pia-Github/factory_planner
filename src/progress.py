"""
progress.py
===========
How much work has already been done on a step? Hours booked so far, the machine the step started on, and the
hours that are left.
 
Function map
------------
progress_table(day)                the open steps of one day with booked and remaining hours (show / save)
    get_progress_info(date)        booked setup / run hours and start machine of every step from the labour tickets
    remaining_work(...)            remaining setup / run hours; used by the planner
 
Input tables (loaded in data.py)
--------------------------------
df_10_labor_ticket                 query 10: one row per labour ticket (a person or a machine booking time)
open_steps                         the open steps of a day (open_steps.py)
 
To change the result, change the table 10_labor_ticket.xlsx in the data folder; there is no own file for the
progress and there are no settings.
 
Caching
-------
The booked hours are cached per day. After re-reading the raw tables call clear_progress_caches().
"""
import pandas as pd
 
from data import df_10_labor_ticket
from open_steps import open_steps
 
MIN_STEP_HOURS = 0.01
TABLE_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "DATE", "BOOKED_SETUP_H", "BOOKED_RUN_H", "START_MACHINE",
                 "REMAINING_SETUP_H", "REMAINING_RUN_H"]
 
_PROGRESS = {}                                   # {day: DataFrame}
 
 
def clear_progress_caches():
    """Forget the booked hours of all days (call it after the raw tables or the labour tickets changed)."""
    _PROGRESS.clear()
 
 
def remaining_work(setup, run, booked_setup, booked_run):
    """
    Remaining setup and run hours of steps, given the hours already booked.
 
    Run: planned run hours minus booked run hours (at least 0).
    Setup: planned setup hours minus booked setup hours (at least 0); 0 as soon as run hours are booked,
    because the setup comes before the production.
 
    Args:
        setup, run:                 planned SETUP_HRS and RUN_HRS (Series).
        booked_setup, booked_run:   booked hours (Series, same index; missing counts as 0).
    Returns:
        (remaining setup hours, remaining run hours) as Series.
    """
    setup, run = setup.fillna(0), run.fillna(0)
    booked_setup, booked_run = booked_setup.fillna(0), booked_run.fillna(0)
    rem_run = (run - booked_run).clip(lower=0)
    rem_setup = (setup - booked_setup).clip(lower=0).where(booked_run <= 0, 0.0)
    return rem_setup, rem_run
 
 
def get_progress_info(date):
    """
    Hours already booked on every step and the machine it ran on, from the labour tickets (query 10) up to day x.
 
    Only tickets with TRANSACTION_DATE <= day x count, so planning for a past day sees the progress of that day.
    Tickets of steps that were not carried out (NOT_EXECUTED = 1, if the column exists) are left out.
    Booked hours per type (setup S, run R): the people's hours if there are any, otherwise the machine's hours
    (both record the same working time, so they are never added). Negative sums (corrections) count as 0.
    The machine is the machine code of the latest machine ticket of the step.
 
    Args:
        date: day x (anything pd.Timestamp understands).
    Returns:
        DataFrame, index 'WORK_ORDER|SEQUENCE_NO' (as text), columns BOOKED_SETUP_H, BOOKED_RUN_H, START_MACHINE.
        Cached per day.
    """
    day = pd.Timestamp(date).normalize()
    if day in _PROGRESS:
        return _PROGRESS[day]
 
    columns = ["BOOKED_SETUP_H", "BOOKED_RUN_H", "START_MACHINE"]
    t = df_10_labor_ticket
    keep = pd.to_datetime(t["TRANSACTION_DATE"], errors="coerce") <= day
    if "NOT_EXECUTED" in t.columns:
        keep &= t["NOT_EXECUTED"].fillna(0).astype(int).eq(0)
    t = t[keep]
    if t.empty:
        _PROGRESS[day] = pd.DataFrame(columns=columns)
        return _PROGRESS[day]
 
    key = (t["WORK_ORDER"].astype(str).str.strip() + "|"
           + pd.to_numeric(t["OPERATION_SEQ"], errors="coerce").astype("Int64").astype(str))
 
    hours = t["HOURS_WORKED"].fillna(0).groupby([key, t["BOOKED_BY"], t["TICKET_TYPE"]]).sum()
    hours = hours.unstack(["BOOKED_BY", "TICKET_TYPE"], fill_value=0)
 
    def booked(who, kind):
        return hours[(who, kind)] if (who, kind) in hours.columns else pd.Series(0.0, index=hours.index)
 
    setup = booked("Person", "S").where(booked("Person", "S") > 0, booked("Machine", "S"))
    run = booked("Person", "R").where(booked("Person", "R") > 0, booked("Machine", "R"))
 
    # Machine of the latest machine ticket.
    mt = t[(t["BOOKED_BY"] == "Machine") & t["MACHINE_CODE"].notna()]
    when = pd.to_datetime(mt["CLOCK_OUT"], errors="coerce").fillna(pd.to_datetime(mt["CLOCK_IN"], errors="coerce"))
    order = when.sort_values(kind="stable", na_position="first").index
    machine = mt.loc[order, "MACHINE_CODE"].astype(str).str.strip().groupby(key.loc[order]).last()
 
    out = pd.concat([setup.clip(lower=0).rename("BOOKED_SETUP_H"),
                     run.clip(lower=0).rename("BOOKED_RUN_H"),
                     machine.rename("START_MACHINE")], axis=1)
    _PROGRESS[day] = out
    return out
 
 
def progress_table(day, show=False, save_to=None):
    """
    The open steps of one day with the hours booked so far and the hours that are left.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    The steps are the open steps of that day (open_steps, with an own open-steps table if there is one). Steps without
    any booking have 0 booked hours and no start machine; their remaining hours are the planned hours.
 
    Args:
        day:     the day x (anything pd.Timestamp understands).
        show:    True = print the table.
        save_to: path of an Excel file; the table is saved there (without index).
    Returns:
        DataFrame with the columns of TABLE_COLUMNS, one row per open step. A one-line summary is printed.
    """
    day = pd.Timestamp(day).normalize()
 
    steps = open_steps(day)
    sequence = steps["OPERATION_SEQ"].astype("Int64").astype(str)
    key = steps["WORK_ORDER"].astype(str) + "|" + sequence
    prog = get_progress_info(day)
    booked_setup = key.map(prog["BOOKED_SETUP_H"]).fillna(0.0)
    booked_run = key.map(prog["BOOKED_RUN_H"]).fillna(0.0)
    rem_setup, rem_run = remaining_work(steps["SETUP_HRS"], steps["RUN_HRS"], booked_setup, booked_run)
 
    table = pd.DataFrame({
        "WORKORDER_BASE_ID": steps["WORK_ORDER"].astype(str).to_numpy(),
        "SEQUENCE_NO": sequence.to_numpy(),
        "DATE": day,
        "BOOKED_SETUP_H": booked_setup.to_numpy(),
        "BOOKED_RUN_H": booked_run.to_numpy(),
        "START_MACHINE": key.map(prog["START_MACHINE"]).to_numpy(),
        "REMAINING_SETUP_H": rem_setup.to_numpy(),
        "REMAINING_RUN_H": rem_run.to_numpy(),
    })[TABLE_COLUMNS]
 
    started = (table["BOOKED_SETUP_H"] > 0) | (table["BOOKED_RUN_H"] > 0)
    all_booked = (steps["PLANNED_H"].to_numpy() > MIN_STEP_HOURS) & \
                 ((table["REMAINING_SETUP_H"] + table["REMAINING_RUN_H"]).to_numpy() <= MIN_STEP_HOURS)
    print(f"{day.date()}: {len(table)} open steps, {int(started.sum())} started, "
          f"{int(all_booked.sum())} with all hours already booked")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(table)
    if save_to is not None:
        table.to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return table
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the booked and remaining hours of the open steps.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    args = parser.parse_args()
 
    progress_table(args.day, show=args.show, save_to=args.save_to)