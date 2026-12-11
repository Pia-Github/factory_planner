"""
machines.py
===========
Which machine can a step run on?
 
Function map
------------
machines_table(day)                the open steps of one day with their machine information (show / save)
    add_machine_info(df)           adds N_MACHINES, MACHINE and ALLOWED_MACHINES to any table of steps; used by the planner
 
Input tables (loaded in data.py)
--------------------------------
df_1_order_to_work_order           query 1: one row per work order (PART_ID)
df_2_work_order_to_operation       query 2: one row per step (OPERATION_TYPE)
df_4_z_planning_resource           query 4: planning resources and their machines
df_8_machine_traceability          query 8: machines the parts really ran on
own_machines                       optional file machines.xlsx (None if there is none), see below
open_steps                         the open steps of a day (open_steps.py)
UNPLANNED_RESOURCE_IDS             resources planned by time, they get no machine (capacities.py)
 
Own values (optional file machines.xlsx in the data folder)
-----------------------------------------------------------
If the file exists, the machines it names are used for the steps it names; for all other steps the machines
are calculated. One row per allowed machine, columns:
 
    WORKORDER_BASE_ID, SEQUENCE_NO, MACHINE_CODE
 
A step with two allowed machines has two rows. The own machines replace ALLOWED_MACHINES (the machines the part
has run on before); N_MACHINES and MACHINE describe the resource and stay calculated.
Machine codes that are not active machines of the resource of the step are ignored with a warning (if no valid
machine is left, the machines are calculated). Steps on resources without machine or planned by time get no machine:
own machines for them are ignored with a warning. Steps of the file that are not in the table are ignored.
Missing columns, empty keys or the same step and machine twice raise an error.
Machine codes should be text in Excel ("3.10").
 
Caching
-------
The tables are read once and cached. After re-reading the raw tables or changing the own file call
clear_machine_caches().
"""
from functools import lru_cache
 
import pandas as pd
from loguru import logger
 
from capacities import UNPLANNED_RESOURCE_IDS
from data import (df_1_order_to_work_order, df_2_work_order_to_operation, df_4_z_planning_resource,
                  df_8_machine_traceability, own_machines)
from open_steps import open_steps
 
OWN_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "MACHINE_CODE"]
TABLE_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "RESOURCE", "N_MACHINES", "MACHINE", "ALLOWED_MACHINES",
                 "SOURCE"]
 
_WARNED = set()                                 # messages about the own file that were already shown
 
 
def clear_machine_caches():
    """Empty all caches. Call this after the raw tables have been re-read or the own file has changed."""
    _active_machines.cache_clear()
    _machine_history.cache_clear()
    _machine_rowids.cache_clear()
    _own_machines.cache_clear()
    _WARNED.clear()
 
 
def _warn_once(message):
    """Shows a warning about the own file only once."""
    if message not in _WARNED:
        _WARNED.add(message)
        logger.warning(f"machines.xlsx: {message}")
 
 
# --------------------------------------------------------------------------------------------
# Machine information
# --------------------------------------------------------------------------------------------
 
@lru_cache(maxsize=1)
def _active_machines():
    """Active machines per resource: Series {RESOURCE: (MACHINE_CODE, ...)} from query 4 (sorted)."""
    pr = df_4_z_planning_resource.copy()
    pr = pr[pr["ACTIVE_PLANNER"].astype(str).str.lower().isin(["true", "1"]) & pr["MACHINE_CODE"].notna()]
    pr["RESOURCE"] = pr["RESOURCE_ID"].astype(str).str.strip().str.lstrip("0")
    pr["MACHINE_CODE"] = pr["MACHINE_CODE"].astype(str).str.strip()
    return pr.groupby("RESOURCE")["MACHINE_CODE"].agg(lambda s: tuple(sorted(s.unique())))
 
 
@lru_cache(maxsize=1)
def _machine_history():
    """Machines a part and operation type have really run on (query 8): Series {(PART_ID, OPERATION_TYPE): frozenset}."""
    ops = df_2_work_order_to_operation[["WORK_ORDER", "OPERATION_SEQ", "OPERATION_TYPE"]].copy()
    ops["SEQUENCE_NO"] = ops["OPERATION_SEQ"].astype("Int64").astype(str)
    ops = ops.drop(columns="OPERATION_SEQ").drop_duplicates(["WORK_ORDER", "SEQUENCE_NO"])
 
    hist = df_8_machine_traceability[["WORK_ORDER", "SEQUENCE_NO", "MACHINE_CODE"]].copy()
    hist["SEQUENCE_NO"] = pd.to_numeric(hist["SEQUENCE_NO"], errors="coerce").astype("Int64").astype(str)
    hist["MACHINE_CODE"] = hist["MACHINE_CODE"].astype(str).str.strip()
    hist = hist.merge(ops, on=["WORK_ORDER", "SEQUENCE_NO"], how="inner")
    hist["PART_ID"] = hist["WORK_ORDER"].map(df_1_order_to_work_order.drop_duplicates("WORK_ORDER")
                                             .set_index("WORK_ORDER")["PART_ID"])
    hist = hist.dropna(subset=["PART_ID", "OPERATION_TYPE"])
    return hist.groupby(["PART_ID", "OPERATION_TYPE"])["MACHINE_CODE"].agg(frozenset)
 
 
@lru_cache(maxsize=1)
def _own_machines():
    """
    The own file checked and cleaned: dict {(WORKORDER_BASE_ID, SEQUENCE_NO): tuple of machine codes (sorted)}.
    Empty if there is no file.
 
    Raises:
        ValueError if columns are missing, a row has an empty key, or the same step and machine is given twice.
    """
    if own_machines is None:
        return {}
 
    missing = [c for c in OWN_COLUMNS if c not in own_machines.columns]
    if missing:
        raise ValueError(f"machines.xlsx: missing columns {missing}")
 
    own = own_machines[OWN_COLUMNS].dropna(how="all").copy()
    incomplete = own.isna().any(axis=1)
    if incomplete.any():
        rows = (own.index[incomplete.to_numpy()] + 2).tolist()            # Excel rows (row 1 is the header)
        raise ValueError(f"machines.xlsx: WORKORDER_BASE_ID, SEQUENCE_NO and MACHINE_CODE must be filled, "
                         f"see rows {rows}")
 
    own["WORKORDER_BASE_ID"] = own["WORKORDER_BASE_ID"].astype(str).str.strip()
    own["SEQUENCE_NO"] = own["SEQUENCE_NO"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    own["MACHINE_CODE"] = own["MACHINE_CODE"].astype(str).str.strip()
 
    twice = own[own.duplicated(OWN_COLUMNS, keep=False)]
    if not twice.empty:
        raise ValueError(f"machines.xlsx: the same step and machine twice: "
                         f"{twice.drop_duplicates().values.tolist()}")
 
    return {key: tuple(sorted(group["MACHINE_CODE"]))
            for key, group in own.groupby(["WORKORDER_BASE_ID", "SEQUENCE_NO"])}
 
 
def _add_machine_info(df):
    """add_machine_info plus a list that says for every row whether the own machines were used."""
    new_cols = ["N_MACHINES", "MACHINE", "ALLOWED_MACHINES"]
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    out = df.drop(columns=new_cols, errors="ignore")
 
    active = out["RESOURCE"].map(_active_machines())                    # tuple of machines, NaN if none
    out["N_MACHINES"] = active.map(lambda t: len(t) if isinstance(t, tuple) else 0).astype(int)
 
    # Part and operation type of every step -> machines it has run on before.
    ops = df_2_work_order_to_operation[["WORK_ORDER", "OPERATION_SEQ", "OPERATION_TYPE"]].rename(
        columns={"WORK_ORDER": "WORKORDER_BASE_ID"})
    ops["SEQUENCE_NO"] = ops["OPERATION_SEQ"].astype("Int64").astype(str)
    ops = ops.drop(columns="OPERATION_SEQ").drop_duplicates(key)
    op_type = out[key].merge(ops, on=key, how="left")["OPERATION_TYPE"].to_numpy()
    part_id = out["WORKORDER_BASE_ID"].map(
        df_1_order_to_work_order.drop_duplicates("WORK_ORDER").set_index("WORK_ORDER")["PART_ID"]).to_numpy()
    history = _machine_history().reindex(pd.MultiIndex.from_arrays([part_id, op_type])).to_numpy()
 
    def allowed(act, used):
        if not isinstance(act, tuple):
            return ()                                                   # resource without machine
        if isinstance(used, frozenset):
            common = tuple(m for m in act if m in used)
            if common:
                return common
        return act                                                      # no history: all active machines
 
    timed = out["RESOURCE"].isin(UNPLANNED_RESOURCE_IDS)                # planned by time: resource only, no machine
    allowed_machines = [() if t else allowed(a, h) for t, a, h in zip(timed, active, history)]
 
    # Own machines replace the machines of the history (only for steps on a resource with machines).
    from_own = [False] * len(out)
    own = _own_machines()
    if own:
        steps = list(zip(out["WORKORDER_BASE_ID"].astype(str), out["SEQUENCE_NO"].astype(str)))
        for i, (step, act, t, resource) in enumerate(zip(steps, active, timed, out["RESOURCE"])):
            if step not in own:
                continue
            if t or not isinstance(act, tuple):
                _warn_once(f"step {step[0]} / {step[1]} is on resource {resource}, which has no machine or is "
                           f"planned by time: own machines ignored")
                continue
            valid = tuple(m for m in act if m in own[step])
            invalid = [m for m in own[step] if m not in act]
            if invalid:
                _warn_once(f"step {step[0]} / {step[1]}: {invalid} are not active machines of resource "
                           f"{resource}: ignored")
            if valid:
                allowed_machines[i] = valid
                from_own[i] = True
    out["ALLOWED_MACHINES"] = allowed_machines
 
    # Machine: the code if there is exactly one, the placeholder '<RESOURCE>_any' if there are several,
    # empty for resources planned by time.
    one = active.map(lambda t: t[0] if isinstance(t, tuple) and len(t) == 1 else None)
    out["MACHINE"] = ((out["RESOURCE"] + "_any").where(out["N_MACHINES"] > 1)
                      .mask(out["N_MACHINES"] == 1, one)
                      .mask(timed))
 
    return out[[c for c in out.columns if c not in new_cols] + new_cols], from_own
 
 
def add_machine_info(df):
    """
    Adds the machine information of every step to a table.
 
    Rule per resource (active machine rows of query 4):
      no machine        -> N_MACHINES = 0, MACHINE empty,                    ALLOWED_MACHINES = ()
      one machine       -> N_MACHINES = 1, MACHINE = that machine,           ALLOWED_MACHINES = (that machine,)
      several machines  -> N_MACHINES >= 2, MACHINE = '<RESOURCE>_any' (placeholder, the machine is chosen in a
                           later step), ALLOWED_MACHINES = the machines this part and operation type have run on
                           (query 8, README A3), restricted to the active machines of the resource. Without
                           history (or no match) every active machine of the resource is allowed.
      planned by time   -> resources in UNPLANNED_RESOURCE_IDS (tumbling, sandblasting, warehouse ...) get no
                           machine, whatever their machine rows say: MACHINE empty, ALLOWED_MACHINES = ().
                           N_MACHINES is kept.
 
    Own values: if machines.xlsx exists (see the module docstring), the machines it names for a step replace
    ALLOWED_MACHINES of that step; N_MACHINES and MACHINE stay calculated.
 
    Columns added (at the end, in this order):
      N_MACHINES         number of active machines of the resource: 0, 1, 2, 3 ...
      MACHINE            see above
      ALLOWED_MACHINES   tuple of machine codes the step may run on
 
    Uses:    df_4_z_planning_resource (RESOURCE_ID, MACHINE_CODE, ACTIVE_PLANNER),
             df_8_machine_traceability (WORK_ORDER, SEQUENCE_NO, MACHINE_CODE),
             df_2_work_order_to_operation (OPERATION_TYPE), df_1_order_to_work_order (PART_ID),
             UNPLANNED_RESOURCE_IDS (resources planned by time), own_machines.
             The history is not date-aware (query 8 has no date). Tables are read once and cached.
    Args:
        df: DataFrame with the columns WORKORDER_BASE_ID, SEQUENCE_NO and RESOURCE.
    Returns:
        Copy of df with the three columns appended. If df already has them, they are replaced.
    """
    return _add_machine_info(df)[0]
 
 
# --------------------------------------------------------------------------------------------
# Machine row IDs
# --------------------------------------------------------------------------------------------
 
@lru_cache(maxsize=1)
def _machine_rowids():
    """ROWID of every active machine row in query 4: dict {(RESOURCE, MACHINE_CODE): ROWID}."""
    pr = df_4_z_planning_resource.copy()
    pr = pr[pr["ACTIVE_PLANNER"].astype(str).str.lower().isin(["true", "1"]) & pr["MACHINE_CODE"].notna()]
    pr["RESOURCE"] = pr["RESOURCE_ID"].astype(str).str.strip().str.lstrip("0")
    pr["MACHINE_CODE"] = pr["MACHINE_CODE"].astype(str).str.strip()
    pr = pr.sort_values("ROWID").drop_duplicates(["RESOURCE", "MACHINE_CODE"])
    return {(r, c): rid for r, c, rid in zip(pr["RESOURCE"], pr["MACHINE_CODE"], pr["ROWID"])}
 
 
# --------------------------------------------------------------------------------------------
# Overview: show / save
# --------------------------------------------------------------------------------------------
 
def machines_table(day, show=False, save_to=None):
    """
    The open steps of one day with their machine information.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    The steps are the open steps of that day (open_steps). The machines are calculated by add_machine_info; own
    machines from machines.xlsx are used if the file exists in the data folder (see the module docstring).
 
    Args:
        day:     the day x (anything pd.Timestamp understands); the machine information itself does not depend on it.
        show:    True = print the table.
        save_to: path of an Excel file; the table is saved there (without index, ALLOWED_MACHINES as text with
                 commas). It is for looking at: it is not in the format of machines.xlsx.
    Returns:
        DataFrame with the columns of TABLE_COLUMNS, one row per open step. ALLOWED_MACHINES is a tuple. SOURCE is
        'own table' if the machines of the step come from the own file, otherwise 'calculated'.
        A one-line summary is printed.
    """
    day = pd.Timestamp(day).normalize()
 
    steps = open_steps(day)
    df = pd.DataFrame({"WORKORDER_BASE_ID": steps["WORK_ORDER"].astype(str).to_numpy(),
                       "SEQUENCE_NO": steps["OPERATION_SEQ"].astype("Int64").astype(str).to_numpy(),
                       "RESOURCE": steps["RESOURCE_ID"].astype(str).str.strip().str.lstrip("0").to_numpy()})
 
    table, from_own = _add_machine_info(df)
    table["SOURCE"] = ["own table" if used else "calculated" for used in from_own]
    table = table[TABLE_COLUMNS]
 
    no_machine = table["ALLOWED_MACHINES"].map(len) == 0
    print(f"{day.date()}: {len(table)} open steps, {int((table['N_MACHINES'] == 1).sum())} on a resource with one "
          f"machine, {int((table['N_MACHINES'] > 1).sum())} with several machines, {int(no_machine.sum())} without "
          f"machine, {sum(from_own)} with own machines")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(table)
    if save_to is not None:
        table.assign(ALLOWED_MACHINES=table["ALLOWED_MACHINES"].map(", ".join)).to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return table
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the machine information of the open steps of a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    args = parser.parse_args()
 
    machines_table(args.day, show=args.show, save_to=args.save_to)