"""
waiting_status.py
=================
Which work orders are away or waiting on day x, and when is the product back?
 
Function map
------------
waiting_status_table(day)          the open steps of one day with their flags (show / save)
    get_away_info(df, date)        adds the flags to any table of steps; used by the planner
 
Input
-----
build_master_df                    master table with one row per step (open_steps.py)
open_steps                         the open steps of a day (open_steps.py)
get_subcontract_durations          typical days of subcontracted steps (capacities.py)
get_unplanned_resource_times       typical waiting days on resources planned by time (capacities.py)
own_waiting_status                 optional file waiting_status.xlsx (None if there is none), see below
 
Own values (optional file waiting_status.xlsx in the data folder)
-----------------------------------------------------------------
If the file exists, its values are used; for everything it does not name, the value is calculated.
Columns (all of them have to be in the file):
 
    WORKORDER_BASE_ID, SEQUENCE_NO, DATE      the step and the day; DATE is required in every row
    IS_AWAY, IS_WAITING                       TRUE or FALSE
    AGAIN_AVAIL_EXT, AGAIN_AVAIL_WAIT         date the product is back
 
Every value column counts on its own: filled = used, empty = calculated. A value is valid for the whole work
order on that day (the flags are per work order, see get_away_info), not only for the step in the row.
Rows of work orders that are not in the table on that day are ignored with a warning. The same step and day
twice, or two steps of a work order on the same day with different values, raise an error.
waiting_status_table(save_to=...) writes this format (plus information columns, which are ignored when reading):
keep only the rows you want to fix, because every filled value in the file counts as an own value.
 
Caching
-------
The typical durations are cached per day. After re-reading the raw tables or changing an own file call
clear_waiting_caches() (and clear_capacity_caches() if capacities changed).
"""
from functools import lru_cache
 
import pandas as pd
from loguru import logger
 
from capacities import get_subcontract_durations, get_unplanned_resource_times
from data import own_waiting_status
from open_steps import build_master_df, open_steps
 
# Columns of the own file: step and day, then the values that can be given.
OWN_KEYS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "DATE"]
VALUE_COLUMNS = ["IS_AWAY", "IS_WAITING", "AGAIN_AVAIL_EXT", "AGAIN_AVAIL_WAIT"]
 
# Columns of the table that waiting_status_table returns.
TABLE_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "DATE", "IS_AWAY", "IS_WAITING", "EXT_TIME", "WAIT_TIME",
                 "AGAIN_AVAIL_EXT", "AGAIN_AVAIL_WAIT", "SOURCE"]
 
_DURATIONS = {}                                 # {day: (subcontract durations, unplanned resource times)}
_WARNED = set()                                 # (work order, day) pairs of the own file that were already reported
 
 
def clear_waiting_caches():
    """Empty all caches. Call this after the raw tables have been re-read or an own file has changed."""
    _DURATIONS.clear()
    _own_status.cache_clear()
    _WARNED.clear()
 
 
def _durations(day):
    """Typical durations (days) for day x, cached per day."""
    if day not in _DURATIONS:
        _DURATIONS[day] = (get_subcontract_durations(day), get_unplanned_resource_times(day))
    return _DURATIONS[day]
 
 
# --------------------------------------------------------------------------------------------
# Own values (optional file waiting_status.xlsx)
# --------------------------------------------------------------------------------------------
 
def _to_bool(values, column):
    """Excel TRUE / FALSE (or the text or 1 / 0) as nullable boolean; empty stays empty, anything else raises."""
    def one(value):
        if pd.isna(value):
            return pd.NA
        text = str(value).strip().lower()
        if text in ("true", "1", "1.0"):
            return True
        if text in ("false", "0", "0.0"):
            return False
        raise ValueError(f"waiting_status.xlsx: {column} must be TRUE or FALSE, got {value!r}")
    return values.map(one).astype("boolean")
 
 
@lru_cache(maxsize=1)
def _own_status():
    """
    The own file checked and cleaned: one row per work order and day, columns VALUE_COLUMNS
    (empty = not given). None if there is no file.
 
    Raises:
        ValueError if columns are missing, a row lacks work order, step or DATE, a value has the wrong format,
        a step is given twice on one day, or two steps of a work order give different values on one day.
    """
    if own_waiting_status is None:
        return None
 
    missing = [c for c in OWN_KEYS + VALUE_COLUMNS if c not in own_waiting_status.columns]
    if missing:
        raise ValueError(f"waiting_status.xlsx: missing columns {missing}")
 
    own = own_waiting_status[OWN_KEYS + VALUE_COLUMNS].dropna(how="all").copy()
    incomplete = own[OWN_KEYS].isna().any(axis=1)
    if incomplete.any():
        rows = (own.index[incomplete.to_numpy()] + 2).tolist()            # Excel rows (row 1 is the header)
        raise ValueError(f"waiting_status.xlsx: WORKORDER_BASE_ID, SEQUENCE_NO and DATE must be filled "
                         f"(DATE is required), see rows {rows}")
 
    own["WORKORDER_BASE_ID"] = own["WORKORDER_BASE_ID"].astype(str).str.strip()
    own["SEQUENCE_NO"] = own["SEQUENCE_NO"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    own["DATE"] = pd.to_datetime(own["DATE"], errors="raise").dt.normalize()
    for column in ["IS_AWAY", "IS_WAITING"]:
        own[column] = _to_bool(own[column], column)
    for column in ["AGAIN_AVAIL_EXT", "AGAIN_AVAIL_WAIT"]:
        own[column] = pd.to_datetime(own[column], errors="raise")
 
    twice = own[own.duplicated(OWN_KEYS, keep=False)]
    if not twice.empty:
        raise ValueError(f"waiting_status.xlsx: the same step and DATE twice: "
                         f"{twice[OWN_KEYS].drop_duplicates().astype(str).values.tolist()}")
 
    by_work_order = own.groupby(["WORKORDER_BASE_ID", "DATE"])
    for column in VALUE_COLUMNS:
        conflict = by_work_order[column].nunique() > 1
        if conflict.any():
            pairs = [(wo, date.date().isoformat()) for wo, date in conflict[conflict].index]
            raise ValueError(f"waiting_status.xlsx: different values of {column} for steps of the same "
                             f"work order and day: {pairs}")
    return by_work_order[VALUE_COLUMNS].first()
 
 
def _own_for_day(day, work_orders):
    """
    Own values that apply on `day` to the given work orders.
    Work orders of the file that are not in `work_orders` are ignored with a warning (once per work order and day).
 
    Returns:
        DataFrame, index WORKORDER_BASE_ID, columns VALUE_COLUMNS; empty if there are none.
    """
    own = _own_status()
    if own is None:
        return pd.DataFrame(columns=VALUE_COLUMNS, index=pd.Index([], name="WORKORDER_BASE_ID"))
 
    rows = own[own.index.get_level_values("DATE") == day].droplevel("DATE")
    known = rows.index.isin(list(work_orders))
    new = [wo for wo in rows.index[~known] if (wo, day) not in _WARNED]
    if new:
        _WARNED.update((wo, day) for wo in new)
        logger.warning(f"waiting_status.xlsx: work orders that are not in the table on {day.date()} "
                       f"are ignored: {new}")
    return rows[known]
 
 
# --------------------------------------------------------------------------------------------
# Away and waiting
# --------------------------------------------------------------------------------------------
 
def get_away_info(df, date):
    """
    Adds the columns 'away' and 'waiting' to a table: which work orders are away or waiting on day x,
    and when the product is back.
 
    Some steps use no machine capacity but take calendar time:
      - subcontracted steps: the product is AWAY at the supplier,
      - steps on resources planned by time (tumbling, sandblasting, warehouse ...): the product is WAITING.
    A work order is away (waiting) on day x if
      1. such a step is still open on day x,
      2. the step before it is already closed (the product really has left), and
      3. the expected time has not passed yet: close date of the previous step + typical duration > day x.
    The typical durations come from get_subcontract_durations and get_unplanned_resource_times (cached per day).
    Only the work orders that are in df are looked at.
 
    Own values: if waiting_status.xlsx exists (see the module docstring), a filled value for a work order and day
    replaces the calculated one (IS_AWAY, IS_WAITING, AGAIN_AVAIL_EXT, AGAIN_AVAIL_WAIT, for every row of the
    work order); empty values stay calculated.
 
    Uses:    build_master_df (columns WORK_ORDER, OPERATION_SEQ, OPERATION_TYPE, RESOURCE_ID,
             OPERATION_CLOSE_DATE, WO_CREATE_DATE, IS_EXTERNAL), get_subcontract_durations,
             get_unplanned_resource_times, own_waiting_status.
    Args:
        df:   DataFrame with the columns WORKORDER_BASE_ID and SEQUENCE_NO (e.g. planning_df).
        date: day x (anything pd.Timestamp understands); past days work as well.
    Returns:
        Copy of df with these columns appended at the end (existing ones are replaced):
        IS_AWAY, IS_WAITING                  True if the work order is away / waiting on day x
        EXT_TIME, WAIT_TIME                  typical duration in days of the step itself
                                             (NaN if the step is not subcontracted / not on a time resource)
        AGAIN_AVAIL_EXT, AGAIN_AVAIL_WAIT    date the product is back (NaT if not away / waiting);
                                             the same for EVERY row of the work order.
    """
    day = pd.Timestamp(date).normalize()
    ext_durations, wait_durations = _durations(day)
 
    # Steps of the work orders in df that exist on day x, in routing order.
    master = build_master_df()
    master = master[master["WORK_ORDER"].isin(df["WORKORDER_BASE_ID"].unique())]
    steps = (master
             .loc[lambda m: m["WO_CREATE_DATE"] <= day,
                  ["WORK_ORDER", "OPERATION_SEQ", "OPERATION_TYPE", "RESOURCE_ID",
                   "OPERATION_CLOSE_DATE", "IS_EXTERNAL"]]
             .sort_values(["WORK_ORDER", "OPERATION_SEQ"]))
 
    # Close date of the previous step, only if it was closed by day x (otherwise the product has not left yet).
    prev = steps.groupby("WORK_ORDER")["OPERATION_CLOSE_DATE"].shift(1)
    prev_close = prev.where(prev <= day)
    is_open = steps["OPERATION_CLOSE_DATE"].isna() | (steps["OPERATION_CLOSE_DATE"] > day)
 
    # Typical duration (days) per step: by operation type for subcontracted steps,
    # by resource for resources planned by time. NaN where the step is not of that kind.
    durations = {
        "EXT": steps["OPERATION_TYPE"].map(ext_durations).where(steps["IS_EXTERNAL"]),
        "WAIT": (steps["RESOURCE_ID"].astype(str).str.strip().str.lstrip("0").map(wait_durations)),
    }
 
    info = pd.DataFrame({
        "WORKORDER_BASE_ID": steps["WORK_ORDER"],
        "SEQUENCE_NO": steps["OPERATION_SEQ"].astype("Int64").astype(str),     # text, as in the output table
    })
    flags = {}
    for kind, flag in [("EXT", "IS_AWAY"), ("WAIT", "IS_WAITING")]:
        info[f"{kind}_TIME"] = durations[kind]
        # Date the product is back: close date of the previous step + typical duration.
        info[f"AGAIN_AVAIL_{kind}"] = prev_close + pd.to_timedelta(durations[kind], unit="D")
 
        # The step blocks the work order if it is open and the product is not back yet.
        blocking = is_open & (info[f"AGAIN_AVAIL_{kind}"] > day)
        by_work_order = info["WORKORDER_BASE_ID"]
        flags[flag] = blocking.groupby(by_work_order).any()
        flags[f"WO_AGAIN_{kind}"] = info[f"AGAIN_AVAIL_{kind}"].where(blocking).groupby(by_work_order).max()
 
    wo_flags = pd.DataFrame(flags)
 
    # Own values of this day replace the calculated ones, value by value (empty = keep the calculated one).
    own = _own_for_day(day, df["WORKORDER_BASE_ID"].unique())
    if not own.empty:
        wo_flags = wo_flags.reindex(wo_flags.index.union(own.index))
        for column, target in [("IS_AWAY", "IS_AWAY"), ("IS_WAITING", "IS_WAITING"),
                               ("AGAIN_AVAIL_EXT", "WO_AGAIN_EXT"), ("AGAIN_AVAIL_WAIT", "WO_AGAIN_WAIT")]:
            wo_flags[target] = own[column].combine_first(wo_flags[target])
 
    # One row per open step that is subcontracted or on a resource planned by time.
    step_info = info[is_open & (info["EXT_TIME"].notna() | info["WAIT_TIME"].notna())]
 
    # Attach to df: times of the step itself via work order + sequence number, flags via work order.
    new_cols = ["IS_AWAY", "IS_WAITING", "EXT_TIME", "WAIT_TIME", "AGAIN_AVAIL_EXT", "AGAIN_AVAIL_WAIT"]
    out = (df.drop(columns=new_cols, errors="ignore")
             .merge(step_info, on=["WORKORDER_BASE_ID", "SEQUENCE_NO"], how="left")
             .merge(wo_flags, left_on="WORKORDER_BASE_ID", right_index=True, how="left"))
 
    # The return date of the work order is valid for every row of the work order.
    out["AGAIN_AVAIL_EXT"] = out["WO_AGAIN_EXT"].combine_first(out["AGAIN_AVAIL_EXT"])
    out["AGAIN_AVAIL_WAIT"] = out["WO_AGAIN_WAIT"].combine_first(out["AGAIN_AVAIL_WAIT"])
 
    out = out[[c for c in df.columns if c not in new_cols] + new_cols]
    return out.astype({"IS_AWAY": "boolean", "IS_WAITING": "boolean",
                       "EXT_TIME": "Float64", "WAIT_TIME": "Float64",
                       "AGAIN_AVAIL_EXT": "datetime64[ns]", "AGAIN_AVAIL_WAIT": "datetime64[ns]"})
 
 
# --------------------------------------------------------------------------------------------
# Overview: show / save
# --------------------------------------------------------------------------------------------
 
def waiting_status_table(day, show=False, save_to=None):
    """
    The open steps of one day with the information whether their work order is away or waiting.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    The steps are the open steps of that day (open_steps). The flags are calculated by get_away_info; own values
    from waiting_status.xlsx are used if the file exists in the data folder (see the module docstring).
 
    Args:
        day:     the day x (anything pd.Timestamp understands).
        show:    True = print the table.
        save_to: path of an Excel file; the table is saved there (without index). The file has the format of
                 waiting_status.xlsx: keep only the rows you want to fix before you use it as own values.
    Returns:
        DataFrame with the columns of TABLE_COLUMNS, one row per open step. SOURCE is 'own table' if at least one
        value of the work order on that day comes from the own file, otherwise 'calculated'.
        A one-line summary is printed.
    """
    day = pd.Timestamp(day).normalize()
 
    steps = open_steps(day)
    df = pd.DataFrame({"WORKORDER_BASE_ID": steps["WORK_ORDER"].astype(str).to_numpy(),
                       "SEQUENCE_NO": steps["OPERATION_SEQ"].astype("Int64").astype(str).to_numpy()})
 
    table = get_away_info(df, day)
    table.insert(2, "DATE", day)
 
    own = _own_for_day(day, table["WORKORDER_BASE_ID"].unique())
    from_own = set(own.index[own.notna().any(axis=1)])
    table["SOURCE"] = ["own table" if wo in from_own else "calculated" for wo in table["WORKORDER_BASE_ID"]]
    table = table[TABLE_COLUMNS]
 
    n_away = table.loc[table["IS_AWAY"].fillna(False).astype(bool), "WORKORDER_BASE_ID"].nunique()
    n_waiting = table.loc[table["IS_WAITING"].fillna(False).astype(bool), "WORKORDER_BASE_ID"].nunique()
    print(f"{day.date()}: {len(table)} open steps in {table['WORKORDER_BASE_ID'].nunique()} work orders, "
          f"{n_away} work orders away, {n_waiting} waiting, {len(from_own)} with own values")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(table)
    if save_to is not None:
        table.to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return table
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save which work orders are away or waiting on a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    args = parser.parse_args()
 
    waiting_status_table(args.day, show=args.show, save_to=args.save_to)