"""
first_steps.py
==============
Which steps are planned first on each resource? The steps that can start now, ranked, reduced to as many steps as the
resource has machines.
 
Function map
------------
first_steps_table(day)             the first steps of one day (iteration 1) as a table (show / save)
    select_first_steps(df)         the steps that can start and the chosen first steps; used by the planner
        reduce_first_steps(...)    cuts the steps to as many per resource as it has machines (ranking)
            started_steps(df)      steps that were started already (hours booked)
 
Input
-----
df_1_order_to_work_order           query 1: one row per work order (PART_ID, PART_TYPE, WO_PURPOSE)
df_2_work_order_to_operation       query 2: department of a resource, planned hours per step
build_master_df                    master table with one row per step (open_steps.py)
_durations                         typical days of subcontracted / waiting steps (waiting_status.py)
For first_steps_table: build_planning_table (planning_table.py), add_material_info and add_block_info (material.py),
get_away_info (waiting_status.py), add_prev_steps (previous_steps.py).
 
Settings (environment variables or .env, see the README; a function argument beats them)
-----------------------------------------------------------------------------------------
PLANNER_SHORTEST_FIRST             true = the work order with the shorter remaining duration goes first (default),
                                   false = the longer one goes first (see reduce_first_steps, criterion 3)
PLANNER_HOURS_PER_DAY              hours that one day of a subcontracted / waiting step counts for in that
                                   remaining duration (default 8)
The departments without a setup criterion (default: forging) are the argument no_setup_departments.
 
Caching
-------
The lookups of query 2 are cached. After re-reading the raw tables call clear_first_steps_caches().
"""
import os
import warnings
from functools import lru_cache
 
import numpy as np
import pandas as pd
 
from data import df_1_order_to_work_order, df_2_work_order_to_operation
from material import add_block_info, add_material_info
from open_steps import build_master_df
from planning_table import build_planning_table
from previous_steps import add_prev_steps
from waiting_status import _durations, get_away_info
 
DEFAULT_HOURS_PER_DAY = 8              # PLANNER_HOURS_PER_DAY
DEFAULT_SHORTEST_FIRST = True          # PLANNER_SHORTEST_FIRST
LATEST = pd.Timestamp.max.floor("D")       # "no due date" counts as latest; whole days fit every date resolution
EARLIEST = pd.Timestamp.min.ceil("D")      # started steps count as the earliest
TABLE_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "DATE", "RESOURCE", "N_MACHINES", "WO_DESIRED_WANT_DATE",
                 "TOTAL_HRS", "CAPACITY_H", "CAP_BEFORE", "CAP_AFTER", "PRIORITY"]
 
 
# --------------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------------
 
def _hours_per_day(argument=None):
    """Hours of one day of a subcontracted / waiting step: the argument if given, else PLANNER_HOURS_PER_DAY, else 8."""
    if argument is not None:
        hours = argument
    else:
        raw = os.environ.get("PLANNER_HOURS_PER_DAY", "").strip()
        if not raw:
            return DEFAULT_HOURS_PER_DAY
        try:
            hours = float(raw)
        except ValueError:
            raise ValueError(f"Environment variable PLANNER_HOURS_PER_DAY must be a number, got {raw!r}") from None
    if not hours > 0:
        raise ValueError(f"hours_per_day must be greater than 0, got {hours} (argument or PLANNER_HOURS_PER_DAY)")
    return hours
 
 
def _shortest_first(argument=None):
    """Direction of the remaining-duration criterion: the argument if given, else PLANNER_SHORTEST_FIRST, else True."""
    if argument is not None:
        return bool(argument)
    raw = os.environ.get("PLANNER_SHORTEST_FIRST", "").strip().lower()
    if not raw:
        return DEFAULT_SHORTEST_FIRST
    if raw in ("true", "1", "yes", "ja"):
        return True
    if raw in ("false", "0", "no", "nein"):
        return False
    raise ValueError(f"Environment variable PLANNER_SHORTEST_FIRST must be true or false, got {raw!r}")
 
 
# --------------------------------------------------------------------------------------------
# Secondary priorization
# --------------------------------------------------------------------------------------------
 
def started_steps(df):
    """
    Finds the steps that were already started (hours booked in the labour tickets).
 
    A started step is planned before all other steps of its resource. If several started steps are pinned to the
    same machine (ALLOWED_MACHINES has exactly one machine), only the one with the earliest due date is planned
    now; the others wait for the next iteration (same machine, so they follow directly after it).
 
    Uses:    columns BOOKED_SETUP_H, BOOKED_RUN_H (see build_planning_df), RESOURCE, ALLOWED_MACHINES,
             WO_DESIRED_WANT_DATE. Without the BOOKED columns no step counts as started.
    Args:
        df: planning table (one row per step).
    Returns:
        (started, defer): two boolean Series with the index of df.
        started = step has booked hours; defer = started step that has to wait because another started step
        on the same machine is earlier.
    """
    no = pd.Series(False, index=df.index)
    if not {"BOOKED_SETUP_H", "BOOKED_RUN_H"} <= set(df.columns):
        return no, no.copy()
 
    started = (df["BOOKED_SETUP_H"].fillna(0) > 0) | (df["BOOKED_RUN_H"].fillna(0) > 0)
    pin = df["ALLOWED_MACHINES"].map(lambda a: a[0] if isinstance(a, tuple) and len(a) == 1 else None)
    due = pd.to_datetime(df["WO_DESIRED_WANT_DATE"]).fillna(LATEST)
 
    order = due[started].sort_values(kind="stable").index          # earliest due date first
    cand = pd.DataFrame({"R": df.loc[order, "RESOURCE"], "P": pin.loc[order]})
    cand = cand[cand["P"].notna()]
    defer = no.copy()
    defer.loc[cand.index[cand.duplicated(["R", "P"])]] = True
    return started, defer
 
 
@lru_cache(maxsize=1)
def _df2_lookup():
    """
    Lookups from df_2_work_order_to_operation that do not change during planning (built once, then cached).
 
    Uses:    df_2_work_order_to_operation (RESOURCE_ID, DEPARTMENT_ID, WORK_ORDER, OPERATION_SEQ, SETUP_HRS, RUN_HRS).
    Returns: (dept, hrs)
             dept: Series, DEPARTMENT_ID per RESOURCE (ID as text without blanks and leading zeros)
             hrs:  DataFrame, one row per step with SETUP_HRS and RUN_HRS
    After re-reading the raw tables, call clear_first_steps_caches().
    """
    d2 = df_2_work_order_to_operation
    resource = d2["RESOURCE_ID"].astype(str).str.strip().str.lstrip("0")
    dept = d2.assign(RESOURCE=resource).drop_duplicates("RESOURCE").set_index("RESOURCE")["DEPARTMENT_ID"]
    hrs = d2[["WORK_ORDER", "OPERATION_SEQ", "SETUP_HRS", "RUN_HRS"]].drop_duplicates(["WORK_ORDER", "OPERATION_SEQ"])
    return dept, hrs
 
 
def clear_first_steps_caches():
    """Forget the cached lookups of query 2 (call it after the raw tables changed)."""
    _df2_lookup.cache_clear()
 
 
def reduce_first_steps(first_step, last_part=None, hours_per_day=None, shortest_first=None,
                       no_setup_departments=("Forgia", "Forging"), rng=None):
    """
    Cuts first_step to first_step_reduced: per resource only as many steps as it has machines (at least 1).
 
    The steps of a resource are ranked by
      -1. started steps first (hours already booked, see started_steps)
      0. due date (WO_DESIRED_WANT_DATE, earliest first; missing counts as latest)
      1. no new setup before new setup: a step needs no new setup if on one of its ALLOWED_MACHINES the last
         planned step was of the same part (README A7). Does not apply to the departments in
         no_setup_departments (forging: every job needs its setup) - there all steps count as "new setup".
         Without last_part (e.g. in iteration 1) every step counts as "new setup".
      2. purpose: Make to order, then Semi-finished, then Make to stock (unknown purpose = Make to order).
         The purpose is WO_PURPOSE, except that every work order of a sales article (PART_TYPE =
         "Articolo di vendita" or "Sales item") counts as Make to order: the data cannot know the
         customer orders of an open work order, so it labels them "Make to stock" (README A10).
      3. remaining duration: sum of this and all following open steps of the work order. Subcontracted
         steps and steps on resources planned by time count with their typical duration in days times
         hours_per_day, all other steps with SETUP_HRS + RUN_HRS.
         shortest_first=True: the work order with the shorter remaining duration goes first. This finishes
         work orders quickly and keeps less work in progress ("shortest processing time first").
         shortest_first=False: the longer one goes first. This lowers the risk that long work orders are late.
      4. random (rng)
    Apart from the started steps, the criteria only decide between steps with the same due date, because the
    due date comes first. Started steps that wait for another started step on the same machine are not chosen
    in this round (see started_steps).
 
    Uses:    columns RESOURCE, N_MACHINES, WORKORDER_BASE_ID, SEQUENCE_NO, PLANNING_DATE, WO_DESIRED_WANT_DATE,
             ALLOWED_MACHINES, BOOKED_SETUP_H, BOOKED_RUN_H; build_master_df, _durations (typical durations of
             subcontracted / waiting steps), _df2_lookup (department per resource and hours per step from
             df_2_work_order_to_operation), df_1_order_to_work_order (PART_ID, PART_TYPE, WO_PURPOSE).
    Args:
        first_step:           first steps per resource (see select_first_steps), with ties on the due date.
        last_part:            dict {MACHINE_CODE: PART_ID of the last step planned on that machine}; None = unknown.
        hours_per_day:        hours that one day of a subcontracted / waiting step counts for
                              (None = PLANNER_HOURS_PER_DAY or 8).
        shortest_first:       direction of criterion 3, see above (None = PLANNER_SHORTEST_FIRST or True).
        no_setup_departments: DEPARTMENT_ID values for which criterion 1 does not apply.
        rng:                  numpy random generator for criterion 4 (default: seed 0).
    Returns:
        first_step_reduced: the chosen rows (original index) with the additional column PRIORITY
        (1, 2, 3 ... per resource, in the order of the ranking).
    """
    if first_step.empty:                      # nothing plannable in this round
        return first_step.assign(PRIORITY=pd.Series(dtype="int64")).copy()
 
    hours_per_day = _hours_per_day(hours_per_day)
    shortest_first = _shortest_first(shortest_first)
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    last_part = last_part or {}
    rng = np.random.default_rng(0) if rng is None else rng
    fs = first_step.copy()
    ref = pd.to_datetime(fs["PLANNING_DATE"]).min()
 
    def clean(s):
        """IDs as text without blanks and leading zeros (as in the other tables)."""
        return s.astype(str).str.strip().str.lstrip("0")
 
    orders = df_1_order_to_work_order.drop_duplicates("WORK_ORDER").set_index("WORK_ORDER")
    dept, hrs = _df2_lookup()                 # built once, not in every round
 
    # 1. Setup: no new setup if one of the allowed machines ran the same part last (not in forging).
    part = fs["WORKORDER_BASE_ID"].map(orders["PART_ID"])
    forging = (fs["RESOURCE"].map(dept).astype(str).str.strip().str.lower()
               .isin([d.lower() for d in no_setup_departments]))
    same_part = pd.Series([pd.notna(p) and any(last_part.get(m) == p for m in allowed)
                           for allowed, p in zip(fs["ALLOWED_MACHINES"], part)], index=fs.index)
    fs["_S"] = np.where(same_part & ~forging, 0, 1)
 
    # 2. Purpose: Make to order (also if unknown) < Semi-finished < Make to stock.
    #    A sales article counts as Make to order, whatever WO_PURPOSE says (A10).
    purpose = fs["WORKORDER_BASE_ID"].map(orders["WO_PURPOSE"])
    part_type = fs["WORKORDER_BASE_ID"].map(orders["PART_TYPE"]).astype(str).str.strip().str.lower()
    purpose = purpose.mask(part_type.isin(["articolo di vendita", "sales item"]), "Make to order")
    fs["_P"] = purpose.map({"Make to order": 0, "Semi-finished": 1, "Make to stock": 2}).fillna(0)
 
    # 3. Remaining duration: this step and all following open steps of the work order.
    m = build_master_df()[["WORK_ORDER", "OPERATION_SEQ", "OPERATION_TYPE", "RESOURCE_ID",
                           "OPERATION_CLOSE_DATE", "IS_EXTERNAL"]]
    m = m[m["WORK_ORDER"].isin(fs["WORKORDER_BASE_ID"].unique())]
    m = m[m["OPERATION_CLOSE_DATE"].isna() | (m["OPERATION_CLOSE_DATE"] > ref)]
    m = m.merge(hrs, on=["WORK_ORDER", "OPERATION_SEQ"], how="left").sort_values(["WORK_ORDER", "OPERATION_SEQ"])
    work = m["SETUP_HRS"].fillna(0) + m["RUN_HRS"].fillna(0)
 
    ext_durations, wait_durations = _durations(pd.Timestamp(ref).normalize())    # cached, see get_away_info
    ext = m["OPERATION_TYPE"].map(ext_durations).where(m["IS_EXTERNAL"])
    wait = clean(m["RESOURCE_ID"]).map(wait_durations)
 
    m["_H"] = np.where(ext.notna(), ext * hours_per_day, np.where(wait.notna(), wait * hours_per_day, work))
    by_wo = m.groupby("WORK_ORDER")["_H"]
    m["_REST"] = by_wo.transform("sum") - by_wo.cumsum() + m["_H"]       # this step + all following steps
    m["SEQUENCE_NO"] = m["OPERATION_SEQ"].astype("Int64").astype(str)
    rest = (fs[key].merge(m.rename(columns={"WORK_ORDER": "WORKORDER_BASE_ID"})[key + ["_REST"]]
                          .drop_duplicates(key), on=key, how="left")["_REST"].to_numpy())
    rest = pd.Series(rest, index=fs.index)
    fs["_R"] = (rest if shortest_first else -rest).fillna(np.inf)        # unknown goes last
 
    # Started steps first, then due date, then criteria 1-3, then random.
    started, defer = started_steps(fs)
    fs["_ST"] = np.where(started, 0, 1)
    fs["_D"] = pd.to_datetime(fs["WO_DESIRED_WANT_DATE"]).fillna(LATEST)
    fs["_X"] = rng.random(len(fs))
    ordered = fs.sort_values(["_ST", "_D", "_S", "_P", "_R", "_X"], kind="stable")
    ordered = ordered[~defer.reindex(ordered.index)]                     # waits for another started step
 
    # Per resource only as many rows as it has machines.
    rank = ordered.groupby("RESOURCE").cumcount()
    ordered["PRIORITY"] = rank + 1
    reduced = ordered[rank < ordered["N_MACHINES"].clip(lower=1)]
    return reduced.drop(columns=["_ST", "_D", "_S", "_P", "_R", "_X"]).sort_index()
 
 
# --------------------------------------------------------------------------------------------
# Select first steps
# --------------------------------------------------------------------------------------------
 
def select_first_steps(df, warn=True, last_part=None, rng=None):
    """
    Selects the steps that are planned first on each resource (the steps that can start now).
 
    Steps:
      1. possible_steps: steps that are not away, not waiting, have no open earlier step and are not blocked by
         material (IS_MATERIAL_BLOCKED, A15) or by a semi-finished part (IS_SEMI_BLOCKED, A8). A started step
         (hours already booked, see started_steps) ignores IS_WAITING, PREV_STEPS and both material blocks: work
         has begun. It is still blocked if it is away.
      2. first_step: per resource the steps with the earliest WO_DESIRED_WANT_DATE. A resource with n machines
         gets n steps; steps with the same due date as the n-th are kept as well (ties). Started steps count
         as the earliest (see started_steps), so they are always in first_step.
      3. CAP_BEFORE = CAPACITY_H (capacity of the week), CAP_AFTER = CAP_BEFORE - TOTAL_HRS.
      4. first_step_reduced: first_step cut to n steps per resource (started steps, due date order).
 
    Uses:    columns IS_AWAY, IS_WAITING, PREV_STEPS, IS_MATERIAL_BLOCKED and IS_SEMI_BLOCKED (missing = False),
             RESOURCE, N_MACHINES, WO_DESIRED_WANT_DATE, CAPACITY_H, TOTAL_HRS (see get_away_info,
             add_prev_steps, add_block_info, get_missing_info).
    Args:
        df:        prepared planning table.
        warn:      warn if CAP_AFTER is negative (the step does not fit into the week).
        last_part: dict {MACHINE_CODE: PART_ID of the last step planned on that machine} (see reduce_first_steps).
        rng:       numpy random generator for the random choice (see reduce_first_steps).
    Returns:
        (first_step, first_step_reduced)
    """
    def flag(col):
        """Boolean Series of a flag column; False if the column does not exist."""
        return (df[col] == True) if col in df.columns else pd.Series(False, index=df.index)
 
    started_all, _ = started_steps(df)
    free = (df["IS_WAITING"] == False) & (df["PREV_STEPS"] == False) & ~flag("IS_MATERIAL_BLOCKED") & ~flag("IS_SEMI_BLOCKED")
    possible = df[(df["IS_AWAY"] == False) & (free | started_all)].copy()
    possible["CAP_BEFORE"] = possible["CAPACITY_H"]
 
    # Per resource: due date of the n-th step (n = number of machines); keep all steps up to this date.
    # Started steps count as the earliest, so they are never cut off here.
    possible["_DATE"] = possible["WO_DESIRED_WANT_DATE"].fillna(LATEST)
    started, defer = started_steps(possible)
    possible.loc[started & ~defer, "_DATE"] = EARLIEST
    by_resource = possible.groupby("RESOURCE")["_DATE"]
    n = np.minimum(possible["N_MACHINES"].clip(lower=1), by_resource.transform("size"))
    nth = possible["_DATE"].where(by_resource.rank(method="first") == n)
    threshold = nth.groupby(possible["RESOURCE"]).transform("max")
    first_step = possible[possible["_DATE"] <= threshold].drop(columns="_DATE").copy()
 
    first_step["CAP_AFTER"] = first_step["CAP_BEFORE"] - first_step["TOTAL_HRS"]
    if warn and (first_step["CAP_AFTER"] < 0).any():
        warnings.warn(f"{int((first_step['CAP_AFTER'] < 0).sum())} steps in first_step have CAP_AFTER < 0")
 
    # Reduce to n steps per resource (started, due date, setup, purpose, remaining duration, random).
    first_step_reduced = reduce_first_steps(first_step, last_part=last_part, rng=rng)
    return first_step, first_step_reduced
 
 
# --------------------------------------------------------------------------------------------
# Table
# --------------------------------------------------------------------------------------------
 
def first_steps_table(day, show=False, save_to=None, seed=0):
    """
    The first steps of one day (iteration 1 of the planner): per resource the steps that are planned first.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    The table is built from the planning table of the day (build_planning_table, with an own planning_table.xlsx if
    there is one), the material information, the away / waiting flags, the earlier steps and the blocks. Like in
    previous_steps_table all steps of the planning table count as members and as open, so changes in open_steps.xlsx
    take effect. Steps marked NOT_TO_PLAN are not left out, as in the planner.
 
    Args:
        day:     the day x (anything pd.Timestamp understands).
        show:    True = print the table.
        save_to: path of an Excel file; the table is saved there (without index).
        seed:    start value of the random choice between equal steps (the planner's default is 0).
    Returns:
        DataFrame with the columns of TABLE_COLUMNS, one row per chosen step (first_step_reduced), sorted by resource
        and PRIORITY. A one-line summary is printed.
    """
    day = pd.Timestamp(day).normalize()
 
    table = build_planning_table(day)
    table = add_material_info(table, day)
    table = get_away_info(table, day)
    table = add_prev_steps(table, day, members_are_open=True)
    table = add_block_info(table, day, members_are_open=True)
 
    first_step, reduced = select_first_steps(table, warn=False, rng=np.random.default_rng(seed))
    reduced = reduced.assign(DATE=day).sort_values(["RESOURCE", "PRIORITY"], kind="stable")[TABLE_COLUMNS]
    reduced = reduced.reset_index(drop=True)
 
    print(f"{day.date()}: {len(reduced)} first steps on {reduced['RESOURCE'].nunique()} resources "
          f"({len(first_step)} steps could start, {len(table)} steps in the planning table)")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(reduced)
    if save_to is not None:
        reduced.to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return reduced
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the first steps per resource of a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    parser.add_argument("--seed", type=int, default=0, help="start value of the random choice (default 0)")
    args = parser.parse_args()
 
    first_steps_table(args.day, show=args.show, save_to=args.save_to, seed=args.seed)