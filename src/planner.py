"""
planner.py
==========
The planner: plans all open steps in iterations. Each iteration puts the first steps of every resource on a machine,
the plan is simulated, and the next iteration starts from there.
 
Function map
------------
plan_iterations(base, first_steps, date)   the whole run: iteration 1 from first_steps, then iterations 2 ... X
    prepare_step_info(remaining, members)  away / waiting / earlier steps / blocks / capacity of the remaining steps
    select_first_steps(...)                the first steps of each resource (first_steps.py)
    split_steps(...)                       steps that do not fit into the week are split (step_timing.py)
    finish_iteration(reduced, k)           week, iteration number and DATE_AFTER of an iteration
    number_orders(iterations)              position of every row in the list of its machine and week
 
Input
-----
The planning table (planning_table.py: build_planning_table, add_material_info, add_block_info) and the first steps
(first_steps.py), see run.py. Machines, capacities, simulation and flags come from machines.py, capacities.py,
open_steps.py (start_simulation, add_simulated_closes, stop_simulation), waiting_status.py, previous_steps.py,
material.py and step_timing.py. df_1_order_to_work_order (PART_ID) is loaded in data.py.
 
There are no settings and no table to show: the settings of a run (max_rounds, weeks_in_advance, seed) are arguments of
plan_iterations; run.py sets them.
 
Fixed steps (optional file planned_steps.xlsx in the data folder)
-----------------------------------------------------------------
Steps that the human planner has planned already. The planner does not plan them again: they come back unchanged as
iteration 0 and occupy their machine (see plan_iterations, place_fixed). If plan_iterations gets no `fixed`
argument (None) and the file exists, the file is used; an empty DataFrame as `fixed` plans from scratch although the
file exists. The file has the columns of RESULT_COLUMNS (all ten have to be in the file). Only seven of them are read,
and these must be filled in every row: WORKORDER_BASE_ID, SEQUENCE_NO, WEEK_YEAR, WEEK_NUMBER, ORDER_NO and
RESOURCE_ROWID (ROWID of the machine row, as in the result); QTY_ADJUSTMENT may be empty (counts as 0).
ROWID, ORDER_NO_DAY and ADJUSTMENT may be empty. Other columns that the planner creates (PLANNING_DATE, TOTAL_HRS,
MACHINE ...) may be in the file, e.g. if a complete result is given back, but they are ignored: hours, dates and
machines are calculated from the data. Missing columns or empty values in a used column raise an error.
"""
import time
from copy import deepcopy
 
import numpy as np
import pandas as pd
from loguru import logger
 
from capacities import UNPLANNED_RESOURCE_IDS, _resource_week_cap, machine_week_cap, week_capacity
from data import df_1_order_to_work_order, own_planned_steps
from first_steps import select_first_steps
from machines import _active_machines, _machine_rowids
from material import add_block_info
from open_steps import add_simulated_closes, start_simulation, stop_simulation
from previous_steps import add_prev_steps
from step_timing import add_date_after, split_steps
from waiting_status import get_away_info
 
RESULT_COLUMNS = ["ROWID", "WEEK_NUMBER", "WEEK_YEAR", "WORKORDER_BASE_ID", "SEQUENCE_NO", "ORDER_NO",
                  "ORDER_NO_DAY", "QTY_ADJUSTMENT", "ADJUSTMENT", "RESOURCE_ROWID"]
FIXED_FILLED_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "WEEK_YEAR", "WEEK_NUMBER", "ORDER_NO", "RESOURCE_ROWID"]
 
 
def _planned_steps_from_file():
    """
    The fixed steps of planned_steps.xlsx; None if there is no file.
 
    Raises:
        ValueError if a column of RESULT_COLUMNS is missing or a used column (FIXED_FILLED_COLUMNS) is empty in a row.
    """
    if own_planned_steps is None:
        return None
 
    table = own_planned_steps.dropna(how="all")
    missing = [c for c in RESULT_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"planned_steps.xlsx: missing columns {missing}")
    empty = table[FIXED_FILLED_COLUMNS].isna().any(axis=1)
    if empty.any():
        rows = (table.index[empty.to_numpy()] + 2).tolist()                 # Excel rows (row 1 is the header)
        raise ValueError(f"planned_steps.xlsx: {FIXED_FILLED_COLUMNS} must be filled, see rows {rows}")
    logger.info(f"planned_steps.xlsx: {len(table)} rows are used as fixed steps")
    return table
 
 
# ## Finish iterations
 
def finish_iteration(reduced, k):
    """
    Adds week, iteration number and DATE_AFTER to the first steps of iteration k.
 
    WEEK_YEAR / WEEK_NUMBER = ISO week of PLANNING_DATE (the day the resource is free = start of the step).
    ITERATION = k. ORDER_NO = k is only a placeholder; plan_iterations recalculates it per RESOURCE_ROWID and
    week at the end (number_orders).
    """
    out = reduced.copy()
    iso = pd.to_datetime(out["PLANNING_DATE"]).dt.isocalendar()
    out["WEEK_YEAR"] = iso["year"].astype("Int64")
    out["WEEK_NUMBER"] = iso["week"].astype("Int64")
    out["ITERATION"] = k
    out["ORDER_NO"] = k
    return add_date_after(out)
 
 
def prepare_step_info(remaining, members):
    """
    Runs the preprocessing on the remaining steps, each step at its own date.
 
    Every row has its own PLANNING_DATE (the day its resource is free). The rows are grouped by this date and
    get_away_info, add_prev_steps and add_block_info run once per date, so every step is checked at the day it
    could start. The static columns (RESOURCE, N_MACHINES, MACHINE, ALLOWED_MACHINES, WO_DESIRED_WANT_DATE,
    SETUP_HRS, RUN_HRS, TOTAL_HRS, MATERIAL_NOT_BEFORE, SEMI_PRODUCERS) are already in `remaining` (from
    get_missing_info / add_material_info on the whole table) and are not recalculated. Only CAPACITY_H changes
    with the date: weekly capacity of the resource in the week of the row's PLANNING_DATE, divided by N_MACHINES
    (at least 1); cached per resource and week.
 
    Args:
        remaining: planning table after get_missing_info and add_material_info, with PLANNING_DATE per row.
        members:   steps that count as earlier steps for add_prev_steps and add_block_info (remaining + already
                   planned steps).
    Returns:
        Prepared planning table (new index).
    """
    parts = []
    for d, g in remaining.groupby("PLANNING_DATE"):
        g = get_away_info(g, d)
        g = add_prev_steps(g, d, members)
        g = add_block_info(g, d, members)
 
        # Capacity of the week of d, one value per resource.
        first = g.dropna(subset=["RESOURCE"]).drop_duplicates("RESOURCE")
        caps = {r["RESOURCE"]: _resource_week_cap(r["RESOURCE"], r["WORKORDER_BASE_ID"], r["SEQUENCE_NO"], d)
                for _, r in first.iterrows()}
        g["CAPACITY_H"] = g["RESOURCE"].map(caps) / g["N_MACHINES"].clip(lower=1)
        g["PLANNING_DATE"] = pd.Timestamp(d).normalize()
        parts.append(g)
    return pd.concat(parts, ignore_index=True)
 
 
def number_orders(iterations):
    """
    Sets ORDER_NO = position of the row in the list of its machine for that week: 1, 2, 3 ... per
    RESOURCE_ROWID and week (WEEK_YEAR, WEEK_NUMBER), no gaps, no duplicates.
 
    Order within a week: PLANNING_DATE, then iteration, then the row order of the iteration. A split step has one
    row (piece) per week, so every piece gets its own number in its week.
    Call it after RESOURCE_ROWID has been set to the ROWID of the machine row.
 
    Args:
        iterations: dict {k: DataFrame} as returned by plan_iterations.
    Returns:
        New dict with the same DataFrames (same index and column order), ORDER_NO recalculated.
    """
    parts = [it.assign(_K=k, _POS=range(len(it)), _IDX=it.index) for k, it in iterations.items()]
    rows = pd.concat(parts, ignore_index=True)
    group = ["RESOURCE_ROWID", "WEEK_YEAR", "WEEK_NUMBER"]
    rows = rows.sort_values(group + ["PLANNING_DATE", "_K", "_POS"], kind="stable")
    rows["ORDER_NO"] = rows.groupby(group, dropna=False).cumcount() + 1
    return {k: (rows[rows["_K"] == k].sort_values("_POS")
                .set_index("_IDX").rename_axis(None).drop(columns=["_K", "_POS"]))
            for k in iterations}
 
 
# ## plan iterations
 
def plan_iterations(base, first_steps, date, max_rounds=3, weeks_in_advance=None, seed=0, state=None, resume=False,
                    fixed=None):
    """
    Plans all open steps: iteration 1 from the first steps, then iterations 2 ... X.
 
    The date of the open steps stays fixed. The plan is simulated: after every iteration the planned steps get
    their DATE_AFTER as simulated close date (see start_simulation), so all helper functions see the plan so far.
 
    Fixed steps (optional, `fixed`): steps that are already planned. They are not planned again and appear
    unchanged in the result as iteration 0. They occupy their machine: the machine is free again only after
    its last fixed row (end of the step), everything else is planned behind it. See place_fixed.
 
    Capacity: every machine works with its own weekly hours (machine_week_cap, query 6). A machine that has 0
    hours in a week gets nothing in that week; for the choice of machine it counts as free from the Monday of the
    next week with hours. Resources without a named machine (planned by time) use the average of the resource.
 
    Material rules (add_material_info, add_block_info): a step whose material is not issued starts the next week at
    the earliest (A15); a step that consumes a semi-finished part waits until the work orders that make it are
    finished (A8). Blocked steps are not planned; the clock of the resource jumps to the day the block ends.
 
    One iteration:
      1. remaining = base minus the steps planned so far (only resources that are still within the horizon).
      2. PLANNING_DATE of a row = day the resource is free (earliest free machine).
      3. prepare_step_info (away / waiting / previous steps / material blocks / capacity at that day).
      4. select_first_steps -> the steps that run next on each resource (as many as the resource has machines).
      5. Machine per step (assign): only machines in ALLOWED_MACHINES; due date first, every machine gets at most
         one step per iteration; a step without a free allowed machine waits for the next iteration. Among the
         allowed machines the one that can work first is taken; on a tie the one where the same part ran last,
         then the lowest machine code. Resources without machine rows or planned by time have no machine
         (MACHINE stays empty). PLANNING_DATE, CAPACITY_H, CAP_BEFORE and CAP_AFTER are set per machine; steps
         that do not fit into the rest of the week are split over consecutive weeks (split_steps); then week,
         ITERATION and DATE_AFTER (finish_iteration).
      6. Resources that have remaining steps but none could start jump to the earliest day a blocked step is
         available again (return from subcontractor / waiting time / end of the earlier step / material /
         semi-finished part).
    The loop ends when the first of these happens: no step remains, max_rounds is reached, every resource has
    reached the planning horizon, or nothing can be planned any more.
 
    If the run fails (error or interrupt), the iterations up to the last complete round are kept and returned
    (not_planned: REASON "run aborted"); the error is logged and stored in state["error"].
 
    Args:
        base:             planning table (all open steps, after get_missing_info, add_material_info and
                          add_block_info).
        first_steps:      candidates of iteration 1: the first steps per resource (first_step_reduced from
                          select_first_steps, before assign / split_steps / finish_iteration). Fixed steps in it
                          are removed.
        date:             planning date (same as in iteration 1).
        max_rounds:       safety limit for the number of rounds (counted from the start of the whole run, also
                          when resuming).
        weeks_in_advance: optional planning horizon in weeks (None = no horizon). The horizon ends on
                          date + weeks_in_advance weeks (inclusive). A machine stops planning as soon as its
                          clock is after that day; other machines and resources keep running.
        seed:             start value of the random choice between steps with the same due date.
        state:            optional dict that is filled after every complete round (keys: iterations, machines,
                          rounds, rng_state, fixed, status, error). Pass state={} to be able to resume.
        resume:           True = continue the run stored in state (same base, first_steps and date; raise
                          max_rounds) instead of starting from iteration 1. The fixed steps are taken from
                          state, the argument `fixed` is ignored.
        fixed:            optional DataFrame of already planned steps. None = use the file planned_steps.xlsx if it
                          exists (see the module docstring), otherwise plan from scratch; an empty DataFrame =
                          plan from scratch. Columns: WORKORDER_BASE_ID, SEQUENCE_NO, WEEK_YEAR, WEEK_NUMBER,
                          ORDER_NO, QTY_ADJUSTMENT, RESOURCE_ROWID (ROWID of the machine row, as in the result).
    Returns:
        iterations:  dict {k: DataFrame} with the first steps of each iteration (1 = first iteration). With fixed
                     steps, key 0 holds the fixed rows. A split step has one row (piece) per week.
                     RESOURCE_ROWID = ROWID of the machine row (resources without machine: the ROWID of the
                     resource row).
        not_planned: table of the steps that could not be planned, with the reason.
    state["status"] is "completed", "max_rounds" (resumable) or "aborted" (resumable).
    """
    date = pd.Timestamp(date).normalize()
    cutoff = None if weeks_in_advance is None else date + pd.Timedelta(weeks=weeks_in_advance)
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    rng = np.random.default_rng(seed)
    rowid_of = _machine_rowids()
    code_of_rowid = {rid: rc for rc, rid in rowid_of.items()}       # machine ROWID -> (RESOURCE, MACHINE_CODE)
    part_of = df_1_order_to_work_order.drop_duplicates("WORK_ORDER").set_index("WORK_ORDER")["PART_ID"]
    if state is None:
        state = {}
    resuming = resume and bool(state.get("iterations"))
    if not resuming:
        state.clear()
 
    def iso(d):
        c = pd.Timestamp(d).isocalendar()
        return (int(c.year), int(c.week))
 
    def is_true(s):
        return s.fillna(False).astype(bool)
 
    def within(day):
        """True if a machine with this free day still plans (no horizon = always)."""
        return cutoff is None or day <= cutoff
 
    # One entry per machine: code (None = no named machine), day it is free, ISO week and CAP_AFTER of its
    # last step, part of its last step.
    n_machines = base.groupby("RESOURCE_ROWID")["N_MACHINES"].first().clip(lower=1)
    resource_of = base.groupby("RESOURCE_ROWID")["RESOURCE"].first()
    active = _active_machines()
    machines = {}
    for rid, n in n_machines.items():
        res = resource_of[rid]
        codes = () if res in UNPLANNED_RESOURCE_IDS else active.get(res, ())
        names = list(codes) if codes else [None] * int(n)
        machines[rid] = [{"code": c, "free": date, "week": None, "cap_after": None, "part": None} for c in names]
 
    def free_order(ms):
        """Machine numbers in the order they become free."""
        return sorted(range(len(ms)), key=lambda i: ms[i]["free"])
 
    def usable_day(res, m):
        """
        First day from which a machine can work: its free day, or - if it has 0 hours in that week - the
        Monday of the next week with hours. Unknown hours (NaN) count as available.
        """
        day = m["free"]
        for _ in range(104):
            cap = machine_week_cap(res, m["code"], day)
            if not cap <= 0:                                    # NaN (unknown) is not <= 0
                return day
            day = day - pd.Timedelta(days=day.weekday()) + pd.Timedelta(weeks=1)
        return day
 
    def match(rows, ms):
        """
        Steps -> machines they may use. Steps are taken in due date order (ties random); a step takes a free
        allowed machine, or moves an earlier step to another allowed machine to get one (so no machine stays
        empty if a step could use it). Machines are compared by the day they can really work (usable_day).
        Returns {row index: machine number}; steps without machine are missing.
        """
        order = rows.sort_values("PRIORITY", kind="stable").index
 
        part = rows["WORKORDER_BASE_ID"].map(part_of)
        code_no = {m["code"]: i for i, m in enumerate(ms)}
 
        def prefs(i_row):
            res = rows.loc[i_row, "RESOURCE"]
            allowed = [code_no[c] for c in rows.loc[i_row, "ALLOWED_MACHINES"] if c in code_no]
            days = {i: usable_day(res, ms[i]) for i in (allowed or range(len(ms)))}   # no list: all machines
            allowed = [i for i, d in days.items() if within(d)]
            return sorted(allowed, key=lambda i: (days[i], ms[i]["part"] != part[i_row], ms[i]["code"]))
 
        owner = {}                                                      # machine number -> row index
 
        def place(i_row, seen):
            for mi in prefs(i_row):
                if mi in seen:
                    continue
                seen.add(mi)
                if mi not in owner or place(owner[mi], seen):
                    owner[mi] = i_row
                    return True
            return False
 
        for i_row in order:
            place(i_row, set())
        return {i_row: mi for mi, i_row in owner.items()}
 
    def assign(reduced):
        """Puts each step on a machine: machine, start day and capacity of that machine."""
        out = reduced.copy()
        out["MACHINE_IDX"] = 0
        out["PLAN_ROWID"] = out["RESOURCE_ROWID"]
        keep = pd.Series(True, index=out.index)
        for rid, idx in out.groupby("RESOURCE_ROWID", sort=False).groups.items():
            ms = machines[rid]
            if ms[0]["code"] is None:                                   # no named machine: earliest free first
                chosen = dict(zip(idx, free_order(ms)))
            else:
                chosen = match(out.loc[idx], ms)
            for i_row in idx:
                if i_row not in chosen:
                    keep[i_row] = False                                 # waits for the next iteration
                    continue
                mi = chosen[i_row]
                m = ms[mi]
                same_week = m["week"] is not None and iso(m["free"]) == m["week"]
                if m["code"] is not None:                               # own weekly hours of this machine
                    cap_week = week_capacity(out.loc[i_row, "RESOURCE"], m["code"],
                                             out.loc[i_row, "WORKORDER_BASE_ID"], out.loc[i_row, "SEQUENCE_NO"],
                                             m["free"], out.loc[i_row, "N_MACHINES"])
                    out.loc[i_row, "CAPACITY_H"] = cap_week
                else:
                    cap_week = out.loc[i_row, "CAPACITY_H"]
                cap_before = m["cap_after"] if same_week else cap_week
                out.loc[i_row, "PLANNING_DATE"] = m["free"]
                out.loc[i_row, "MACHINE_IDX"] = mi
                out.loc[i_row, "CAP_BEFORE"] = cap_before
                out.loc[i_row, "CAP_AFTER"] = cap_before - out.loc[i_row, "TOTAL_HRS"]
                if m["code"] is not None:
                    out.loc[i_row, "MACHINE"] = m["code"]
                    out.loc[i_row, "PLAN_ROWID"] = rowid_of[(out.loc[i_row, "RESOURCE"], m["code"])]
        return out[keep]
 
    def register(done):
        """Books planned steps on their machines and simulates their close date."""
        for (rid, mi), g in done.groupby(["RESOURCE_ROWID", "MACHINE_IDX"], sort=False):
            r = g.iloc[-1]                                      # last piece of the step on this machine
            week = (int(r["WEEK_YEAR"]), int(r["WEEK_NUMBER"]))
            free = r["DATE_AFTER"]
            if r["CAP_AFTER"] <= 0 and iso(free) == week:       # week is full: next step starts next Monday
                free = free - pd.Timedelta(days=free.weekday()) + pd.Timedelta(weeks=1)
            machines[rid][int(mi)].update(free=free, cap_after=r["CAP_AFTER"], week=week,
                                          part=part_of.get(r["WORKORDER_BASE_ID"]))
        last_piece = done.drop_duplicates(key, keep="last")     # the step ends with its last piece
        add_simulated_closes(last_piece[key], last_piece["DATE_AFTER"])
 
    def place_fixed(fx):
        """
        Books the fixed (already planned) rows on their machines. Needs the simulation to be running.
 
        Rows are taken step by step in the order of the input (WEEK_YEAR, WEEK_NUMBER, ORDER_NO). A row starts
        on the Monday of its week or when the machine is free, whichever is later. Hours of a row = remaining
        hours of the step (TOTAL_HRS of base) x share of the row; share = (END_QTY - QTY_ADJUSTMENT) of the row
        divided by the sum over the step (equal shares if that is 0). The capacity of the week is the one of the
        machine (week_capacity). Week, ORDER_NO, QTY_ADJUSTMENT and RESOURCE_ROWID stay as given. Rows whose step
        is not in base (closed / unknown) or whose RESOURCE_ROWID does not belong to the resource of the step are
        ignored (logged).
 
        Returns:
            DataFrame in the format of an iteration (ITERATION = 0, internal RESOURCE_ROWID, PLAN_ROWID = given
            ROWID), or None if no row could be used. The machines are booked (clock, week, capacity) and the
            steps get their simulated close date.
        """
        need = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "WEEK_YEAR", "WEEK_NUMBER", "ORDER_NO",
                "QTY_ADJUSTMENT", "RESOURCE_ROWID"]
        missing = [c for c in need if c not in fx.columns]
        if missing:
            raise ValueError(f"fixed: missing columns {missing}")
        fx = fx[need].rename(columns={"RESOURCE_ROWID": "GIVEN_ROWID"}).copy()
        fx["SEQUENCE_NO"] = pd.to_numeric(fx["SEQUENCE_NO"]).astype("Int64").astype(str)
        fx["WEEK_YEAR"] = pd.to_numeric(fx["WEEK_YEAR"]).astype(int)
        fx["WEEK_NUMBER"] = pd.to_numeric(fx["WEEK_NUMBER"]).astype(int)
        fx["QTY_ADJUSTMENT"] = pd.to_numeric(fx["QTY_ADJUSTMENT"]).fillna(0.0)
        fx["GIVEN_ROWID"] = pd.to_numeric(fx["GIVEN_ROWID"])
 
        info = (base.drop_duplicates(key)
                    .drop(columns=["WEEK_YEAR", "WEEK_NUMBER", "ORDER_NO", "QTY_ADJUSTMENT"], errors="ignore"))
        fx = fx.merge(info, on=key, how="left", indicator=True)
        unknown = fx["_merge"] != "both"
        if unknown.any():
            logger.warning(f"fixed: {int(unknown.sum())} rows ignored (step is not in the planning table)")
        fx = fx[~unknown].drop(columns="_merge")
        if fx.empty:
            return None
 
        # Hours per row: share of the step's hours by quantity of the row.
        piece = (fx["END_QTY"] - fx["QTY_ADJUSTMENT"]).clip(lower=0).fillna(0.0)
        total = piece.groupby([fx[c] for c in key]).transform("sum")
        n_rows = fx.groupby(key)["RESOURCE"].transform("size")
        share = (piece / total.where(total > 0)).fillna(1.0 / n_rows)
        fx["PIECE_QTY"] = piece
        fx["TOTAL_HRS"] = fx["TOTAL_HRS"].fillna(0.0) * share
 
        fx = fx.sort_values(["WEEK_YEAR", "WEEK_NUMBER", "ORDER_NO"], kind="stable")
        frames = []
        for _, g in fx.groupby(key + ["GIVEN_ROWID"], sort=False):
            first = g.iloc[0]
            res, rid, given = first["RESOURCE"], first["RESOURCE_ROWID"], first["GIVEN_ROWID"]
            ms = machines[rid]
            if given in code_of_rowid and code_of_rowid[given][0] == res:      # a named machine of the resource
                names = [m["code"] for m in ms]
                if code_of_rowid[given][1] not in names:
                    logger.warning(f"fixed: {first['WORKORDER_BASE_ID']} {first['SEQUENCE_NO']} ignored "
                                   f"(machine of ROWID {given:g} is not a planning machine)")
                    continue
                mi = names.index(code_of_rowid[given][1])
            elif given == rid:                                                  # resource row: earliest free place
                mi = free_order(ms)[0]
            else:
                logger.warning(f"fixed: {first['WORKORDER_BASE_ID']} {first['SEQUENCE_NO']} ignored "
                               f"(RESOURCE_ROWID {given:g} does not belong to resource {res})")
                continue
 
            free, week, cap_after = ms[mi]["free"], ms[mi]["week"], ms[mi]["cap_after"]
            rows = []
            for part_no, (_, r) in enumerate(g.iterrows(), start=1):
                monday = pd.to_datetime(f"{int(r['WEEK_YEAR'])}-{int(r['WEEK_NUMBER']):02d}-1", format="%G-%V-%u")
                start = max(free, monday)
                cap_week = week_capacity(res, ms[mi]["code"], r["WORKORDER_BASE_ID"], r["SEQUENCE_NO"],
                                         start, r["N_MACHINES"])
                cap_before = cap_after if (week is not None and iso(start) == week) else cap_week
                hours = float(r["TOTAL_HRS"])
                date_after = add_date_after(pd.DataFrame({"PLANNING_DATE": [start], "CAPACITY_H": [cap_week],
                                                          "TOTAL_HRS": [hours]}))["DATE_AFTER"].iloc[0]
                cap_after = cap_before - hours
                week = (int(r["WEEK_YEAR"]), int(r["WEEK_NUMBER"]))
                free = date_after
                if cap_after <= 0 and iso(free) == week:                        # week is full: next Monday
                    free = free - pd.Timedelta(days=free.weekday()) + pd.Timedelta(weeks=1)
 
                row = r.copy()
                row["PLANNING_DATE"], row["CAPACITY_H"] = start, cap_week
                row["CAP_BEFORE"], row["CAP_AFTER"], row["TOTAL_HRS"] = cap_before, cap_after, hours
                row["DATE_AFTER"], row["MACHINE_IDX"] = date_after, mi
                if ms[mi]["code"] is not None:
                    row["MACHINE"] = ms[mi]["code"]
                row["PLAN_ROWID"], row["SPLIT_PART"], row["ITERATION"] = given, part_no, 0
                rows.append(row)
            step = pd.DataFrame(rows).reset_index(drop=True)
            register(step)                                                      # clock of the machine + close date
            frames.append(step)
 
        if not frames:
            return None
        out = pd.concat(frames, ignore_index=True).drop(columns="GIVEN_ROWID")
        for c in ["WEEK_YEAR", "WEEK_NUMBER"]:
            out[c] = out[c].astype("Int64")
        out["PLANNING_DATE"] = pd.to_datetime(out["PLANNING_DATE"])
        out["DATE_AFTER"] = pd.to_datetime(out["DATE_AFTER"])
        logger.info(f"fixed: {len(out)} rows of {out.drop_duplicates(key).shape[0]} steps booked on their machines")
        return out
 
    def last_parts():
        """Part of the last planned step per machine code: {MACHINE_CODE: PART_ID} (for the setup criterion)."""
        return {m["code"]: m["part"] for ms in machines.values() for m in ms
                if m["code"] is not None and m["part"] is not None}
 
    def advance(prepared, selected, placed):
        """Moves the clock of resources that have remaining steps but could start none. True if one moved."""
        # End of the planned (simulated) earlier step of the same work order, per row.
        r = prepared[key].assign(_SEQ=prepared["SEQUENCE_NO"].astype(int), _ROW=prepared.index)
        p = placed[key + ["DATE_AFTER"]].assign(_SEQ=placed["SEQUENCE_NO"].astype(int))
        m = r.merge(p, on="WORKORDER_BASE_ID", suffixes=("", "_P"))
        m = m[m["_SEQ_P"] < m["_SEQ"]]
        sim_end = m.groupby("_ROW")["DATE_AFTER"].max().reindex(prepared.index)
 
        # Day a blocked step is available again: all blocks must be over (rounded up to a full day).
        d = prepared["PLANNING_DATE"]
        until = pd.concat([
            prepared["AGAIN_AVAIL_EXT"].where(is_true(prepared["IS_AWAY"])),
            prepared["AGAIN_AVAIL_WAIT"].where(is_true(prepared["IS_WAITING"])),
            sim_end.where(is_true(prepared["PREV_STEPS"]) & (sim_end > d)),
            prepared["AGAIN_AVAIL_MATERIAL"].where(is_true(prepared["IS_MATERIAL_BLOCKED"])),
            prepared["AGAIN_AVAIL_SEMI"].where(is_true(prepared["IS_SEMI_BLOCKED"])),
        ], axis=1).max(axis=1).dt.ceil("D")
        new_day = until.groupby(prepared["RESOURCE_ROWID"]).min()
 
        moved = False
        for rid, day in new_day.items():
            if rid in selected or pd.isna(day):
                continue
            for mach in machines[rid]:
                if mach["free"] < day:
                    mach["free"], moved = day, True
        return moved
 
    def snapshot():
        """Stores the state after a complete round (used for the results of an aborted run and for resume)."""
        state.update(iterations=dict(iterations), machines=deepcopy(machines), rounds=rounds,
                     rng_state=rng.bit_generator.state, fixed=fixed_df)
 
    def with_fixed(p):
        """Planned rows (p may be None) together with the fixed rows; only the step keys are needed."""
        parts = [x for x in (fixed_df, p) if x is not None and len(x)]
        return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=key)
 
    hit_limit, hit_horizon, error = False, False, None
    last, rounds = None, 0
    iterations, placed, fixed_df = {}, None, None
 
    start_simulation(date)
    try:
        if resuming:
            # Continue after the last complete round stored in state; rebuild the simulated close dates.
            iterations = dict(state["iterations"])
            machines.clear()
            machines.update(deepcopy(state["machines"]))
            rng.bit_generator.state = state["rng_state"]
            rounds = state["rounds"]
            fixed_df = state.get("fixed")
            planned = pd.concat(iterations.values(), ignore_index=True)
            for part_df in (fixed_df, planned):
                if part_df is not None:
                    lp = part_df.drop_duplicates(key, keep="last")
                    add_simulated_closes(lp[key], lp["DATE_AFTER"])
            placed = with_fixed(planned)
            logger.info(f"Resume after iteration {len(iterations)} (round {rounds}), "
                        f"{max_rounds - rounds} rounds left")
        else:
            # Fixed steps first: they occupy their machines before iteration 1 starts.
            if fixed is None:
                fixed = _planned_steps_from_file()                      # None if there is no file
            if fixed is not None and len(fixed):
                fixed_df = place_fixed(fixed)
            state["fixed"] = fixed_df
 
            # Iteration 1 from the first steps (without the fixed ones).
            candidates = first_steps
            if fixed_df is not None:
                is_fixed = pd.MultiIndex.from_frame(first_steps[key]).isin(pd.MultiIndex.from_frame(fixed_df[key]))
                candidates = first_steps[~is_fixed]
            if candidates.empty:
                first = None
            else:
                first = finish_iteration(split_steps(assign(candidates)), 1)
                iterations = {1: first}
                register(first)
            placed = with_fixed(first)
            snapshot()
            logger.info(f"Start: {len(base)} steps, {0 if first is None else len(first)} rows planned in iteration 1"
                        + (f", planning horizon until {cutoff.date()}" if cutoff is not None else ""))
 
        while True:
            merged = base.merge(placed[key].drop_duplicates(), on=key, how="left", indicator=True)
            unplanned = merged[merged["_merge"] == "left_only"].drop(columns="_merge").reset_index(drop=True)
            if unplanned.empty:
                break
 
            # Only resources that still have a machine within the horizon keep planning.
            free = {rid: min(m["free"] for m in ms) for rid, ms in machines.items()}
            n_active = {rid: sum(1 for m in ms if within(m["free"])) for rid, ms in machines.items()}
            remaining = unplanned[unplanned["RESOURCE_ROWID"].map(n_active).fillna(0) > 0].reset_index(drop=True)
            if remaining.empty:
                hit_horizon = True
                break
            if rounds >= max_rounds:
                hit_limit = True
                break
            rounds += 1
 
            t0 = time.time()
            logger.info(f"Round {rounds}: planning iteration {len(iterations) + 1}, "
                        f"{len(remaining)} steps remaining")
 
            # Each row starts on the day its resource is free (earliest free machine).
            remaining["PLANNING_DATE"] = remaining["RESOURCE_ROWID"].map(free)
            # Previous steps are checked against ALL unplanned steps, also those outside the horizon.
            members = pd.concat([unplanned[key], placed[key]], ignore_index=True).drop_duplicates()
            prepared = prepare_step_info(remaining, members)
            last = prepared
 
            _, reduced = select_first_steps(prepared, warn=False, last_part=last_parts(), rng=rng)      # CAP_AFTER < 0 is normal here
            if cutoff is not None and not reduced.empty:
                # Per resource only as many steps as it has machines within the horizon.
                rank = reduced.groupby("RESOURCE_ROWID", sort=False).cumcount()
                reduced = reduced[rank < reduced["RESOURCE_ROWID"].map(n_active)]
            if not reduced.empty:
                k = len(iterations) + 1
                reduced = finish_iteration(split_steps(assign(reduced)), k)
                iterations[k] = reduced
                register(reduced)
                placed = pd.concat([placed, reduced], ignore_index=True)
 
            moved = advance(prepared, set(reduced["RESOURCE_ROWID"]), placed)
            snapshot()                                          # round complete: this state is kept
            logger.info(f"Round {rounds}: {len(reduced)} rows planned, clocks moved: {moved}, "
                        f"{time.time() - t0:.1f} s")
            if reduced.empty and not moved:
                break                                                   # nothing can be planned any more
    except (Exception, KeyboardInterrupt) as exc:
        if not state.get("iterations"):
            raise                                               # nothing to keep yet
        error = exc
        logger.opt(exception=exc).error(
            f"Run aborted: {exc!r}. Results up to iteration {len(state['iterations'])} are kept "
            f"(state['status'] = 'aborted', resume with resume=True).")
    finally:
        stop_simulation()
 
    if error is not None:                                       # back to the last complete round
        iterations = dict(state["iterations"])
        fixed_df = state.get("fixed")
        placed = with_fixed(pd.concat(iterations.values(), ignore_index=True))
 
    # Steps that could not be planned, with the reason.
    merged = base.merge(placed[key].drop_duplicates(), on=key, how="left", indicator=True)
    left = merged[merged["_merge"] == "left_only"][key + ["RESOURCE", "RESOURCE_ROWID"]]
    if error is not None:
        left = left.assign(REASON="run aborted")
    elif last is not None and not left.empty:
        flags = ["PREV_STEPS", "IS_AWAY", "IS_WAITING", "IS_SEMI_BLOCKED", "IS_MATERIAL_BLOCKED"]
        left = left.merge(last[key + flags], on=key, how="left")
        reason = np.select(
            [is_true(left["PREV_STEPS"]), is_true(left["IS_AWAY"]), is_true(left["IS_WAITING"]),
             is_true(left["IS_SEMI_BLOCKED"]), is_true(left["IS_MATERIAL_BLOCKED"])],
            ["earlier step of the work order is not planned", "work order away", "work order waiting",
             "waiting for semi-finished part", "material not issued (next week at the earliest)"],
            default="no start possible")
        left = left[key + ["RESOURCE", "RESOURCE_ROWID"]].assign(REASON=reason)
    else:
        left = left.assign(REASON="not planned")
 
    if error is None:
        # Steps of resources that reached the planning horizon.
        beyond = left["RESOURCE_ROWID"].map(
            lambda rid: not any(within(m["free"]) for m in machines[rid]))
        left.loc[beyond, "REASON"] = "planning horizon reached"
        if hit_limit:
            left.loc[~beyond, "REASON"] = "max_rounds reached"
    not_planned = left.drop(columns="RESOURCE_ROWID").reset_index(drop=True)
 
    # The fixed rows come back as iteration 0 (state["iterations"] stays without them).
    n_iterations = len(iterations)
    if fixed_df is not None:
        iterations = {0: fixed_df, **iterations}
 
    # RESOURCE_ROWID of the output = ROWID of the machine row (internally it was the resource's key).
    # state["iterations"] keeps the internal version (needed for resume).
    iterations = {k: it.assign(RESOURCE_ROWID=it["PLAN_ROWID"]).drop(columns="PLAN_ROWID")
                  for k, it in iterations.items()}
    iterations = number_orders(iterations)          # ORDER_NO: 1, 2, 3 ... per machine row and week
 
    state["status"] = "aborted" if error is not None else ("max_rounds" if hit_limit else "completed")
    state["error"] = None if error is None else repr(error)
 
    message = (f"{len(iterations)} DataFrames created (iterations 1-{n_iterations}"
               + (", 0 = fixed steps" if fixed_df is not None else "")
               + f"), {len(not_planned)} steps not planned")
    if error is not None:
        logger.warning(f"Planning aborted: {message}")
    elif hit_limit:
        logger.warning(f"Planning stopped (max_rounds reached): {message}")
    elif hit_horizon:
        logger.success(f"Planning completed (horizon {cutoff.date()} reached on all resources): {message}")
    else:
        logger.success(f"Planning completed: {message}")
    return iterations, not_planned