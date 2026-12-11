"""
planning_table.py
=================
The planning table: one row per open step of day x with everything the planner needs to know about the step.
 
Function map
------------
planning_table(day)                the planning table with the column SOURCE (show / save)
    build_planning_table(day)      the planning table as the planner needs it (without SOURCE)
        build_planning_df(day)     start list: the open steps, progress, RESOURCE_ROWID, marks "not to plan"
        get_missing_info(df, day)  adds resource, machines, due date, hours, quantities, capacity and planning date
 
Input
-----
open_steps                         the open steps of a day (open_steps.py)
build_master_df                    master table with one row per step (open_steps.py)
get_progress_info, remaining_work  booked hours and the hours that are left (progress.py)
add_machine_info                   machines of a step (machines.py)
get_planning_info                  capacity of a resource (capacities.py)
df_2_work_order_to_operation       query 2: planned hours and quantities per step
df_4_z_planning_resource           query 4: planning resources and their machines
own_planning_table                 optional file planning_table.xlsx (None if there is none), see below
 
Own values (optional file planning_table.xlsx in the data folder)
-----------------------------------------------------------------
The human planner can give values of the planning table in the file planning_table.xlsx. There are two ways to use it.
 
Variant 2 (default): a table with only some rows or with gaps. The values of the file are used; everything that
is empty or missing is calculated. Required columns: WORKORDER_BASE_ID, SEQUENCE_NO (one row per step). All other
columns are optional:
 
    RESOURCE, RESOURCE_ROWID, START_MACHINE, NOT_TO_PLAN, NOT_TO_PLAN_REASON, WO_DESIRED_WANT_DATE,
    PLANNING_DATE, N_MACHINES, CAPACITY_H, SETUP_HRS, RUN_HRS, TOTAL_HRS, DONE_QTY, START_QTY, END_QTY,
    BOOKED_SETUP_H, BOOKED_RUN_H
 
Every value counts on its own: filled = used, empty = calculated. A given value replaces only its own column; columns
that depend on it are not calculated again (give RESOURCE_ROWID, N_MACHINES and CAPACITY_H as well if you change
RESOURCE, and TOTAL_HRS if you change SETUP_HRS or RUN_HRS).
Not read in variant 2: the plan positions (WEEK_YEAR, WEEK_NUMBER, ORDER_NO, QTY_ADJUSTMENT, ADJUSTMENT; steps that
are planned already are given to the planner as 'fixed') and the machines (MACHINE, ALLOWED_MACHINES; use
machines.xlsx). Such columns are ignored; a warning names them if they have values.
Rows of steps that are not in the table (not open on day x, finished, no active resource) are ignored with a warning.
Rows that are not in the file are added and calculated. A missing key column, an empty key, the same step twice or a
value in the wrong format raise an error.
planning_table(save_to=...) writes this format (plus SOURCE, which is ignored when reading): keep only the rows and
values you want to fix, because every filled value in the file counts as an own value.
 
Variant 1 (use_file_as_is=True, command line --use-file-as-is): the file is a complete planning table and the
starting point of the plan. It is read and handed on as it is: nothing is calculated, added, left out or checked
(whether the steps are open, whether the values are right is the human planner's responsibility). Only the data types
are converted (numbers, dates, TRUE / FALSE; an empty NOT_TO_PLAN counts as FALSE; ALLOWED_MACHINES is text with
commas, e.g. "2.1, 2.2", and becomes a tuple, empty = no machine) and the columns the planner needs (REQUIRED_COLUMNS)
must be there, otherwise there is an error with the missing names. MACHINE and ALLOWED_MACHINES are read in this
variant, because nothing is calculated. Without the file there is an error. The planning table of planning_table(
save_to=...) is such a file.
 
Caching
-------
Nothing is cached, only the warnings about the own file are remembered; clear_planning_caches() forgets them.
"""
import numpy as np
import pandas as pd
from loguru import logger
 
from capacities import UNPLANNED_RESOURCE_IDS, get_planning_info
from data import df_2_work_order_to_operation, df_4_z_planning_resource, own_planning_table
from machines import _active_machines, add_machine_info
from open_steps import build_master_df, open_steps
from progress import MIN_STEP_HOURS, get_progress_info, remaining_work
 
PLANNING_COLUMNS = [
    "WEEK_NUMBER", "WEEK_YEAR", "WORKORDER_BASE_ID", "SEQUENCE_NO", "ORDER_NO",
    "QTY_ADJUSTMENT", "ADJUSTMENT", "RESOURCE_ROWID"
]
 
EXCLUDED_RESOURCE_IDS = ("402", "136", "406", "407", "140", "705")   # tumbling, sandblasting, warehouse, robotic finishing cell (A4, A5)

KEYS = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
OWN_NUMBERS = ["RESOURCE_ROWID", "N_MACHINES", "CAPACITY_H", "SETUP_HRS", "RUN_HRS", "TOTAL_HRS", "DONE_QTY",
               "START_QTY", "END_QTY", "BOOKED_SETUP_H", "BOOKED_RUN_H"]
OWN_DATES = ["WO_DESIRED_WANT_DATE", "PLANNING_DATE"]
OWN_TEXTS = ["RESOURCE", "START_MACHINE", "NOT_TO_PLAN_REASON"]
OWN_FLAGS = ["NOT_TO_PLAN"]
OWN_COLUMNS = OWN_NUMBERS + OWN_DATES + OWN_TEXTS + OWN_FLAGS
REQUIRED_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "RESOURCE_ROWID", "RESOURCE", "N_MACHINES", "MACHINE",
                    "ALLOWED_MACHINES", "WO_DESIRED_WANT_DATE", "CAPACITY_H", "SETUP_HRS", "RUN_HRS", "TOTAL_HRS",
                    "DONE_QTY", "PLANNING_DATE", "START_QTY", "END_QTY", "BOOKED_SETUP_H", "BOOKED_RUN_H",
                    "START_MACHINE", "NOT_TO_PLAN", "QTY_ADJUSTMENT"]    # what the planner needs (variant 1)
NOT_READ = ["WEEK_YEAR", "WEEK_NUMBER", "ORDER_NO", "QTY_ADJUSTMENT", "ADJUSTMENT", "MACHINE", "ALLOWED_MACHINES"]
 
_WARNED = set()                                 # messages about the own file that were already shown
 
 
def clear_planning_caches():
    """Forget which warnings about the own file were shown (call it after the own file changed)."""
    _WARNED.clear()
 
 
def _warn_once(message):
    """Logs a message about the own file once."""
    if message not in _WARNED:
        _WARNED.add(message)
        logger.warning(message)
 
 
# --------------------------------------------------------------------------------------------
# Start list
# --------------------------------------------------------------------------------------------
 
def build_planning_df(date):
    """
    Builds the start list of the planning table: all open steps of day x (nothing is filtered out except
    steps that are finished or cannot be written).
 
    Steps:
      1. Open steps of day x from open_steps (status filter automatically from the data stand on).
      2. Progress from the labour tickets up to day x (get_progress_info): booked setup / run hours and the machine
         the step started on. Steps with hours whose remaining hours are 0 count as closed and are left out.
      3. Resource -> RESOURCE_ROWID: first active row of the resource in df_4_z_planning_resource
         (for resources with several machines the machine with the lowest MACHINE_CODE).
      4. Steps whose resource has no active row cannot be written: they are dropped and counted.
      5. Steps that should not be in the suggested plan stay in the table and are marked:
           NOT_TO_PLAN          True if at least one reason applies
           NOT_TO_PLAN_REASON   "resource excluded" (EXCLUDED_RESOURCE_IDS, README A4, A5) and / or
                                "no hours" (SETUP_HRS + RUN_HRS <= MIN_STEP_HOURS, README A5), separated by "; "
      6. Only the columns of PLANNING_COLUMNS are kept (plus the marks, the progress columns and the quantities).
 
    Uses:    open_steps, get_progress_info, remaining_work, df_2_work_order_to_operation (START_QTY, END_QTY),
             df_4_z_planning_resource (ROWID, RESOURCE_ID, MACHINE_CODE, ACTIVE_PLANNER).
    Args:
        date: day x of the plan (anything pd.Timestamp understands).
    Returns:
        DataFrame, one row per step to plan. Filled: WORKORDER_BASE_ID, SEQUENCE_NO, QTY_ADJUSTMENT (0),
        RESOURCE_ROWID, START_QTY, END_QTY, BOOKED_SETUP_H, BOOKED_RUN_H, START_MACHINE, NOT_TO_PLAN,
        NOT_TO_PLAN_REASON. All other columns are empty.
    """
    def clean(s):
        """Resource IDs as text without blanks and leading zeros (as in the other tables)."""
        return s.astype(str).str.strip().str.lstrip("0")
 
    steps = open_steps(date)
 
    # Step 2: progress of started steps; finished steps are left out.
    prog = get_progress_info(date)
    key = steps["WORK_ORDER"].astype(str) + "|" + steps["OPERATION_SEQ"].astype("Int64").astype(str)
    booked_setup = key.map(prog["BOOKED_SETUP_H"]).fillna(0.0)
    booked_run = key.map(prog["BOOKED_RUN_H"]).fillna(0.0)
    start_machine = key.map(prog["START_MACHINE"])
    rem_setup, rem_run = remaining_work(steps["SETUP_HRS"], steps["RUN_HRS"], booked_setup, booked_run)
    finished = (steps["PLANNED_H"] > MIN_STEP_HOURS) & ((rem_setup + rem_run) <= MIN_STEP_HOURS)
    print(f"treated as closed: {int(finished.sum())} steps (all hours already booked)")
    started = (booked_setup > 0) | (booked_run > 0)
    print(f"started steps in the table: {int((started & ~finished).sum())}")
    steps, booked_setup, booked_run, start_machine = (x[~finished] for x in (steps, booked_setup, booked_run, start_machine))
 
    # Step 3: one ROWID per resource.
    res = df_4_z_planning_resource.copy()
    res["RESOURCE_ID"] = clean(res["RESOURCE_ID"])
    active = res[res["ACTIVE_PLANNER"].astype(str).str.lower().isin(["true", "1"])]
    active = active.sort_values(["RESOURCE_ID", "MACHINE_CODE"], na_position="last")
    rowid_by_resource = active.drop_duplicates("RESOURCE_ID").set_index("RESOURCE_ID")["ROWID"]
 
    resource = clean(steps["RESOURCE_ID"])
    rowid = resource.map(rowid_by_resource)
 
    # Step 4: drop steps without an active resource row.
    print(f"dropped {rowid.isna().sum()} of {len(steps)} open steps (no active resource row)")
    keep = rowid.notna()
    steps, rowid, resource, booked_setup, booked_run, start_machine = (
        x[keep] for x in (steps, rowid, resource, booked_setup, booked_run, start_machine))
 
    # Step 5: mark the steps that should not be planned.
    flags = pd.DataFrame({
        "resource excluded": resource.isin(EXCLUDED_RESOURCE_IDS),
        "no hours": steps["PLANNED_H"] <= MIN_STEP_HOURS,
    })
    reason = flags.apply(lambda r: "; ".join(r.index[r.to_numpy()]), axis=1)
    print(f"marked as not to plan: {int(flags.any(axis=1).sum())} of {len(steps)} steps")
    print(flags.sum().to_string())
 
    out = pd.DataFrame({
        "WORKORDER_BASE_ID": steps["WORK_ORDER"],
        "SEQUENCE_NO": steps["OPERATION_SEQ"].astype("Int64").astype(str),    # text, as in the planners' table
        "QTY_ADJUSTMENT": 0,
        "RESOURCE_ROWID": rowid,
    })
 
    # Step 6: columns of the planning table only; the marks and the progress columns are added.
    out = out.reindex(columns=PLANNING_COLUMNS).reset_index(drop=True)
    out["NOT_TO_PLAN"] = flags.any(axis=1).to_numpy()
    out["NOT_TO_PLAN_REASON"] = reason.where(reason != "", None).to_numpy()
    out["BOOKED_SETUP_H"] = booked_setup.to_numpy()
    out["BOOKED_RUN_H"] = booked_run.to_numpy()
    out["START_MACHINE"] = start_machine.to_numpy()
 
    # Quantities of the step (needed for splitting); they stay in the planning tables, not in result_df.
    qty = df_2_work_order_to_operation[["WORK_ORDER", "OPERATION_SEQ", "START_QTY", "END_QTY"]].rename(
        columns={"WORK_ORDER": "WORKORDER_BASE_ID"})
    qty["SEQUENCE_NO"] = qty["OPERATION_SEQ"].astype("Int64").astype(str)
    qty = qty.drop(columns="OPERATION_SEQ").drop_duplicates(["WORKORDER_BASE_ID", "SEQUENCE_NO"])
    return out.merge(qty, on=["WORKORDER_BASE_ID", "SEQUENCE_NO"], how="left")
 
 
# --------------------------------------------------------------------------------------------
# Missing information
# --------------------------------------------------------------------------------------------
 
def get_missing_info(df, date):
    """
    Adds the resource, machine, due date, hours, capacity and planning date of every step to a table.
 
    Columns added (at the end, in this order):
      RESOURCE              RESOURCE_ID of the step (without blanks and leading zeros)
      N_MACHINES, MACHINE, ALLOWED_MACHINES
                            machine information, see add_machine_info. A step that was started on a machine
                            (START_MACHINE, an active machine of its resource) stays on it: ALLOWED_MACHINES is
                            only that machine, also if the history would not allow it.
      WO_DESIRED_WANT_DATE  desired due date of the work order
      CAPACITY_H            weekly capacity of the resource in hours, per machine (divided by N_MACHINES,
                            at least 1) - taken from get_planning_info
      SETUP_HRS, RUN_HRS    setup / run hours still to do: planned hours (query 2) minus the booked hours
                            (BOOKED_SETUP_H, BOOKED_RUN_H from build_planning_df), see remaining_work
      TOTAL_HRS             SETUP_HRS + RUN_HRS (missing values count as 0)
      DONE_QTY              pieces already made: END_QTY x booked run hours / planned run hours (rounded, 0 if
                            nothing is booked)
      PLANNING_DATE         day x the plan was made for (the date argument), the same for all rows
 
    Uses:    build_master_df (columns WORK_ORDER, OPERATION_SEQ, RESOURCE_ID, WO_DESIRED_WANT_DATE),
             df_2_work_order_to_operation (SETUP_HRS, RUN_HRS), add_machine_info, remaining_work,
             get_planning_info (RESOURCE_CAP, MACHINE_CAP).
    Args:
        df:   DataFrame with the columns WORKORDER_BASE_ID and SEQUENCE_NO (e.g. the result of build_planning_df).
        date: day x of the plan; used for the capacity and stored in PLANNING_DATE.
    Returns:
        Copy of df with the columns appended. If df already has them, they are replaced
        and moved to the end.
    """
    new_cols = ["RESOURCE", "N_MACHINES", "MACHINE", "ALLOWED_MACHINES", "WO_DESIRED_WANT_DATE",
                "CAPACITY_H", "SETUP_HRS", "RUN_HRS", "TOTAL_HRS", "DONE_QTY", "PLANNING_DATE"]
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
 
    def clean(s):
        """IDs as text without blanks and leading zeros (as in the other tables)."""
        return s.astype(str).str.strip().str.lstrip("0")
 
    master = build_master_df()
 
    # Resource of every step.
    steps = pd.DataFrame({
        "WORKORDER_BASE_ID": master["WORK_ORDER"],
        "SEQUENCE_NO": master["OPERATION_SEQ"].astype("Int64").astype(str),    # text, as in the output table
        "RESOURCE": clean(master["RESOURCE_ID"]),
    }).drop_duplicates(key)
 
    # Desired due date per work order.
    want_date = master.drop_duplicates("WORK_ORDER").set_index("WORK_ORDER")["WO_DESIRED_WANT_DATE"]
 
    # Planned hours per step.
    hrs = (df_2_work_order_to_operation[["WORK_ORDER", "OPERATION_SEQ", "SETUP_HRS", "RUN_HRS"]]
           .rename(columns={"WORK_ORDER": "WORKORDER_BASE_ID"}))
    hrs["SEQUENCE_NO"] = hrs["OPERATION_SEQ"].astype("Int64").astype(str)
    hrs = hrs.drop(columns="OPERATION_SEQ").drop_duplicates(key)
 
    out = (df.drop(columns=new_cols, errors="ignore")
             .merge(steps, on=key, how="left")
             .merge(hrs, on=key, how="left"))
    out["WO_DESIRED_WANT_DATE"] = out["WORKORDER_BASE_ID"].map(want_date)
 
    # Started steps: only the remaining hours count, the pieces already made are DONE_QTY.
    out["DONE_QTY"] = 0.0
    if {"BOOKED_SETUP_H", "BOOKED_RUN_H"} <= set(out.columns):
        run_planned = out["RUN_HRS"].fillna(0)
        rem_setup, rem_run = remaining_work(out["SETUP_HRS"], out["RUN_HRS"],
                                            out["BOOKED_SETUP_H"], out["BOOKED_RUN_H"])
        share = (out["BOOKED_RUN_H"].fillna(0) / run_planned.where(run_planned > 0)).clip(upper=1).fillna(0)
        if "END_QTY" in out.columns:
            out["DONE_QTY"] = np.floor(out["END_QTY"] * share + 0.5).fillna(0)
        out["SETUP_HRS"], out["RUN_HRS"] = rem_setup, rem_run
    out["TOTAL_HRS"] = out["SETUP_HRS"].fillna(0) + out["RUN_HRS"].fillna(0)
 
    # Number of machines, machine and allowed machines.
    out = add_machine_info(out)
 
    # A step started on a machine stays on it (also if the history does not allow it), but only on an active
    # machine of its resource: otherwise there is no planning row to write.
    if "START_MACHINE" in out.columns:
        active = out["RESOURCE"].map(_active_machines())
        timed = out["RESOURCE"].isin(UNPLANNED_RESOURCE_IDS)
        usable = pd.Series([(not t) and isinstance(a, tuple) and isinstance(m, str) and m in a
                            for t, a, m in zip(timed, active, out["START_MACHINE"])], index=out.index)
        out["ALLOWED_MACHINES"] = [(m,) if u else a for u, m, a in zip(usable, out["START_MACHINE"],
                                                                      out["ALLOWED_MACHINES"])]
        out["MACHINE"] = out["MACHINE"].mask(usable, out["START_MACHINE"])
 
    # Capacity belongs to the resource, not to the step: one get_planning_info call per resource.
    # Resource capacity if there is one, otherwise machine capacity.
    caps = {}
    for _, r in out.dropna(subset=["RESOURCE"]).drop_duplicates("RESOURCE").iterrows():
        info = get_planning_info(r["WORKORDER_BASE_ID"], r["SEQUENCE_NO"], date).iloc[0]
        caps[r["RESOURCE"]] = info["RESOURCE_CAP"] if pd.notna(info["RESOURCE_CAP"]) else info["MACHINE_CAP"]
 
    # Several machines: capacity per machine.
    out["CAPACITY_H"] = out["RESOURCE"].map(caps) / out["N_MACHINES"].clip(lower=1)
 
    # Day x of the plan, the same for all rows (date only, no time).
    out["PLANNING_DATE"] = pd.Timestamp(date).normalize()
 
    return out[[c for c in df.columns if c not in new_cols] + new_cols]
 
 
# --------------------------------------------------------------------------------------------
# Own values
# --------------------------------------------------------------------------------------------
 
def _to_flag(values, column):
    """TRUE / FALSE (also text such as 'true', 'ja', '1') as booleans; empty stays empty."""
    words = {"true": True, "1": True, "1.0": True, "yes": True, "ja": True,
             "false": False, "0": False, "0.0": False, "no": False, "nein": False}
 
    def one(value):
        if pd.isna(value):
            return np.nan
        if isinstance(value, (bool, np.bool_)):
            return bool(value)
        word = str(value).strip().lower()
        if word not in words:
            raise ValueError(f"planning_table.xlsx: column {column} must be TRUE or FALSE, not {value!r}")
        return words[word]
 
    return values.map(one)
 
 
def _convert(values, column):
    """The values of one column of the file as numbers, dates or booleans (other columns stay as they are)."""
    try:
        if column in OWN_NUMBERS or column == "QTY_ADJUSTMENT":
            return pd.to_numeric(values)
        if column in OWN_DATES:
            return pd.to_datetime(values)
        if column in OWN_FLAGS:
            return _to_flag(values, column)
    except (ValueError, TypeError) as exc:
        if str(exc).startswith("planning_table.xlsx"):
            raise
        raise ValueError(f"planning_table.xlsx: column {column} has values in the wrong format ({exc})") from exc
    return values
 
 
def _own_table():
    """
    The own file checked and cleaned: one row per step (index WORKORDER_BASE_ID, SEQUENCE_NO), columns OWN_COLUMNS
    that are in the file (empty = not given). None if there is no file.
 
    Raises:
        ValueError if a key column is missing, a row lacks work order or step, a step is given twice, or a value has
        the wrong format (number, date, TRUE / FALSE).
    """
    if own_planning_table is None:
        return None
 
    missing = [c for c in KEYS if c not in own_planning_table.columns]
    if missing:
        raise ValueError(f"planning_table.xlsx: missing columns {missing}")
 
    own = own_planning_table.dropna(how="all").copy()
    incomplete = own[KEYS].isna().any(axis=1)
    if incomplete.any():
        rows = (own.index[incomplete.to_numpy()] + 2).tolist()            # Excel rows (row 1 is the header)
        raise ValueError(f"planning_table.xlsx: WORKORDER_BASE_ID and SEQUENCE_NO must be filled, see rows {rows}")
 
    own["WORKORDER_BASE_ID"] = own["WORKORDER_BASE_ID"].astype(str).str.strip()
    own["SEQUENCE_NO"] = own["SEQUENCE_NO"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    twice = own[own.duplicated(KEYS, keep=False)]
    if not twice.empty:
        raise ValueError(f"planning_table.xlsx: the same step twice: "
                         f"{twice[KEYS].drop_duplicates().values.tolist()}")
 
    columns = [c for c in OWN_COLUMNS if c in own.columns]
    unused = [c for c in own.columns if c not in KEYS + OWN_COLUMNS and c != "SOURCE"
              and (c not in NOT_READ or own[c].notna().any())]
    if unused:
        _warn_once(f"planning_table.xlsx: columns that are not read are ignored: {unused}")
 
    for column in columns:
        values = _convert(own[column], column)
        if column in OWN_TEXTS:
            values = values.where(values.isna(), values.astype(str).str.strip()).replace("", np.nan)
            if column == "RESOURCE":
                values = values.where(values.isna(), values.str.lstrip("0"))
        own[column] = values
    return own.set_index(KEYS)[columns]
 
 
def _apply_own(table, own):
    """
    Puts the own values over the calculated table, column by column (variant 2).
 
    Rows of the file whose step is not in the table are ignored with a warning.
 
    Returns:
        (table, used): the table and a boolean Series: True where a row got at least one own value.
    """
    keys = pd.MultiIndex.from_frame(table[KEYS])
    known = own.index.isin(keys)
    if not known.all():
        _warn_once(f"planning_table.xlsx: steps that are not in the planning table are ignored: "
                   f"{[tuple(k) for k in own.index[~known]]}")
    own = own[known]
 
    table = table.copy()
    given = own.reindex(keys)
    used = pd.Series(False, index=table.index)
    for column in own.columns:
        if column not in table.columns:
            continue
        values = pd.Series(given[column].to_numpy(), index=table.index)
        mask = values.notna()
        if not mask.any():
            continue
        merged = table[column].astype(object).where(~mask, values.astype(object))
        if column in OWN_NUMBERS:
            merged = pd.to_numeric(merged)
        elif column in OWN_DATES:
            merged = pd.to_datetime(merged)
        elif column in OWN_FLAGS:
            merged = merged.astype(bool)
        table[column] = merged
        used |= mask
    return table, used
 
 
def _file_as_is():
    """
    Variant 1: the file as the planning table. Only the data types are converted, nothing is calculated or checked.
 
    Raises:
        ValueError if there is no file, columns of REQUIRED_COLUMNS are missing or a value has the wrong format.
    """
    if own_planning_table is None:
        raise ValueError("use_file_as_is: the file planning_table.xlsx does not exist in the data folder")
 
    table = own_planning_table.dropna(how="all").reset_index(drop=True)          # empty lines of the sheet
    missing = [c for c in REQUIRED_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"planning_table.xlsx: missing columns {missing} (all of them are needed when the file "
                         f"is used as it is)")
 
    for column in table.columns:
        table[column] = _convert(table[column], column)
    table["NOT_TO_PLAN"] = table["NOT_TO_PLAN"].fillna(False).astype(bool)
    table["ALLOWED_MACHINES"] = table["ALLOWED_MACHINES"].map(
        lambda text: () if pd.isna(text) else tuple(m.strip() for m in str(text).split(",") if m.strip()))
    return table.drop(columns="SOURCE", errors="ignore")
 
 
def _build(day, use_file_as_is):
    """The planning table and the boolean Series 'row has own values'."""
    if use_file_as_is:
        table = _file_as_is()
        return table, pd.Series(True, index=table.index)
 
    own = _own_table()
    table = get_missing_info(build_planning_df(day), day)
    if own is None:
        return table, pd.Series(False, index=table.index)
    return _apply_own(table, own)
 
 
def build_planning_table(date, use_file_as_is=False):
    """
    The planning table as the planner needs it: build_planning_df, get_missing_info and the own values of
    planning_table.xlsx (if the file exists, see the module docstring).
 
    Args:
        date:           day x of the plan (anything pd.Timestamp understands).
        use_file_as_is: True = variant 1: planning_table.xlsx is the complete planning table and is handed on as it is
                        (only data types are converted, nothing is calculated or checked; no file or missing
                        columns raise an error). False (default) = variant 2: the table is calculated and the values
                        of the file (if there is one) are put over it.
    Returns:
        DataFrame, one row per step, without the column SOURCE.
    """
    return _build(pd.Timestamp(date).normalize(), use_file_as_is)[0]
 
 
def planning_table(day, show=False, save_to=None, use_file_as_is=False):
    """
    The planning table of one day with the column SOURCE.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    Args:
        day:            the day x (anything pd.Timestamp understands).
        show:           True = print the table.
        save_to:        path of an Excel file; the table is saved there (without index, ALLOWED_MACHINES as text with
                        commas). It has the format of planning_table.xlsx plus SOURCE.
        use_file_as_is: see build_planning_table.
    Returns:
        DataFrame as build_planning_table plus SOURCE: 'own table' if the row has at least one value from
        planning_table.xlsx (every row with use_file_as_is), otherwise 'calculated'. A one-line summary is printed.
    """
    day = pd.Timestamp(day).normalize()
    table, used = _build(day, use_file_as_is)
    table = table.assign(SOURCE=np.where(used, "own table", "calculated"))
 
    print(f"{day.date()}: {len(table)} steps in the planning table, {int(table['NOT_TO_PLAN'].sum())} marked as not "
          f"to plan, {int(used.sum())} with own values" + (" (file used as it is)" if use_file_as_is else ""))
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(table)
    if save_to is not None:
        joined = table["ALLOWED_MACHINES"].map(lambda a: ", ".join(a) if isinstance(a, tuple) else a)
        table.assign(ALLOWED_MACHINES=joined).to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return table
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the planning table of a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    parser.add_argument("--use-file-as-is", action="store_true",
                        help="use planning_table.xlsx as the complete planning table, nothing is calculated")
    args = parser.parse_args()
 
    planning_table(args.day, show=args.show, save_to=args.save_to, use_file_as_is=args.use_file_as_is)