"""
material.py
===========
Which steps must wait for material or for a semi-finished part?
 
Function map
------------
material_table(day)                the open steps of one day with the material information and the blocks (show / save)
    add_material_info(df, date)    material information of every step (README A8 and A15)
    add_block_info(df, date)       blocks on day x that follow from it; used by the planner
 
Input tables (loaded in data.py)
--------------------------------
df_1_order_to_work_order           query 1: one row per work order (PART_ID, WO_PURPOSE)
df_11_material_requirement         query 11: material lines per step
build_master_df, data_stand        master table and data stand (open_steps.py)
open_steps                         the open steps of a day (open_steps.py)
 
To change the result, change the two tables in the data folder; there is no own file for material.
The rules can be switched off with the constants below (USE_MATERIAL_RULE, USE_SEMI_RULE).
"""
import numpy as np
import pandas as pd
 
from data import df_1_order_to_work_order, df_11_material_requirement
from open_steps import build_master_df, data_stand, open_steps
 
USE_MATERIAL_RULE = True            # A15: material not issued (R / F) -> step starts next week at the earliest
MATERIAL_ISSUED_SHARE = 0.9         # old extraction of query 11: a line counts as issued from this share of REQUIRED_QTY on (rounding)
USE_SEMI_RULE = True                # A8: semi-finished work orders come before the step that consumes them
 
TABLE_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "DATE", "WO_OWN_WANT_DATE", "WO_DESIRED_WANT_DATE",
                 "MATERIAL_NOT_BEFORE", "IS_MATERIAL_BLOCKED", "AGAIN_AVAIL_MATERIAL",
                 "SEMI_PRODUCERS", "IS_SEMI_BLOCKED", "AGAIN_AVAIL_SEMI"]
 
 
# --------------------------------------------------------------------------------------------
# Material information
# --------------------------------------------------------------------------------------------
 
def add_material_info(df, date):
    """
    Adds the material information of query 11 to a table (README A8 and A15).
 
    Columns added (at the end):
      MATERIAL_NOT_BEFORE  A15: Monday of the week after `date` for a step with a material line that is not issued
                           and whose part is not made by an open semi-finished work order; NaT otherwise. Only
                           from the data stand on (the material status is not known for earlier days) and only if
                           USE_MATERIAL_RULE. A line is "not issued" if
                             - query 11 has REQUIREMENT_STATUS: the status is R or F (new extraction);
                             - otherwise (old extraction): ISSUED_QTY < REQUIRED_QTY (missing ISSUED_QTY = 0; a
                               line without REQUIRED_QTY is never "not issued").
                           Without both ways the rule is off (a note is printed).
      SEMI_PRODUCERS       A8: tuple of the work orders in df that make a semi-finished part ("Semi-finished") this
                           step consumes (link by part: REQUIRED_PART_ID = PART_ID); () if there are none or
                           USE_SEMI_RULE is False.
      WO_OWN_WANT_DATE     the due date of the work order itself (kept before it is changed, see below).
    WO_DESIRED_WANT_DATE is replaced (only if USE_SEMI_RULE): a semi-finished work order gets the earlier of its own
    due date and the due dates of the work orders that consume its part, also over several levels, so that it is
    planned in time.
 
    Uses:    df_11_material_requirement (WORK_ORDER, OPERATION_SEQ, REQUIRED_PART_ID and REQUIREMENT_STATUS or
             REQUIRED_QTY + ISSUED_QTY), df_1_order_to_work_order (PART_ID, WO_PURPOSE), data_stand.
    Args:
        df:   DataFrame with WORKORDER_BASE_ID, SEQUENCE_NO, WO_DESIRED_WANT_DATE (e.g. planning_df after
              get_missing_info).
        date: planning day (anything pd.Timestamp understands).
    Returns:
        Copy of df with the columns added; existing ones are replaced.
    """
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    day = pd.Timestamp(date).normalize()
    own_due = df["WO_OWN_WANT_DATE"].fillna(df["WO_DESIRED_WANT_DATE"]) if "WO_OWN_WANT_DATE" in df.columns else df["WO_DESIRED_WANT_DATE"]
    out = df.drop(columns=["MATERIAL_NOT_BEFORE", "SEMI_PRODUCERS", "WO_OWN_WANT_DATE"], errors="ignore").copy()
    out["WO_OWN_WANT_DATE"] = pd.to_datetime(own_due).to_numpy()
    out["WO_DESIRED_WANT_DATE"] = out["WO_OWN_WANT_DATE"]
 
    # Material lines of the consuming steps that are in the table.
    src = df_11_material_requirement
    has_status = "REQUIREMENT_STATUS" in src.columns
    has_qty = {"REQUIRED_QTY", "ISSUED_QTY"} <= set(src.columns)
    cols = ["WORK_ORDER", "OPERATION_SEQ", "REQUIRED_PART_ID"]
    cols += ["REQUIREMENT_STATUS"] if has_status else (["REQUIRED_QTY", "ISSUED_QTY"] if has_qty else [])
    q = src[cols].copy()
    q["WORKORDER_BASE_ID"] = q["WORK_ORDER"].astype(str).str.strip()
    q["SEQUENCE_NO"] = pd.to_numeric(q["OPERATION_SEQ"], errors="coerce").astype("Int64").astype(str)
    q["PART"] = q["REQUIRED_PART_ID"].astype(str).str.strip()
    if has_status:
        q["LINE_NOT_ISSUED"] = q["REQUIREMENT_STATUS"].astype(str).str.strip().str.upper().isin(["R", "F"])
    elif has_qty:
        required = pd.to_numeric(q["REQUIRED_QTY"], errors="coerce").fillna(0)
        issued = pd.to_numeric(q["ISSUED_QTY"], errors="coerce").fillna(0)
        q["LINE_NOT_ISSUED"] = (required > 0) & (issued < MATERIAL_ISSUED_SHARE * required)
    else:
        q["LINE_NOT_ISSUED"] = False
    q = q.merge(out[key].drop_duplicates(), on=key, how="inner")
 
    # Open semi-finished work orders (in the table) that make the required part.
    orders = df_1_order_to_work_order.drop_duplicates("WORK_ORDER").copy()
    orders["PART"] = orders["PART_ID"].astype(str).str.strip()
    wos = set(out["WORKORDER_BASE_ID"])
    semi = orders[orders["WORK_ORDER"].isin(wos) & (orders["WO_PURPOSE"] == "Semi-finished")]
    producers_of = semi.groupby("PART")["WORK_ORDER"].agg(tuple)
    q["PRODUCERS"] = [tuple(p for p in t if p != wo) if isinstance(t, tuple) else ()
                      for t, wo in zip(q["PART"].map(producers_of), q["WORKORDER_BASE_ID"])]
    q["SEMI"] = q["PRODUCERS"].map(len) > 0
    q["NOT_ISSUED"] = q["LINE_NOT_ISSUED"] & ~q["SEMI"]                  # a semi-finished part follows A8, not A15
 
    if not USE_SEMI_RULE:
        q["PRODUCERS"], q["SEMI"] = [()] * len(q), False
    per_step = q.groupby(key).agg(
        SEMI_PRODUCERS=("PRODUCERS", lambda s: tuple(sorted({p for t in s for p in t}))),
        _NOT_ISSUED=("NOT_ISSUED", "any")).reset_index()
    out = out.merge(per_step, on=key, how="left")
    out["SEMI_PRODUCERS"] = out["SEMI_PRODUCERS"].map(lambda t: t if isinstance(t, tuple) else ())
 
    # A15: only from the data stand on, only if switched on and only if query 11 has a usable signal.
    not_before = day - pd.Timedelta(days=day.weekday()) + pd.Timedelta(weeks=1)
    use_a15 = USE_MATERIAL_RULE and (has_status or has_qty) and day >= data_stand()
    out["MATERIAL_NOT_BEFORE"] = pd.Series(
        np.where(use_a15 & out["_NOT_ISSUED"].fillna(False).astype(bool), not_before, pd.NaT),
        index=out.index).astype("datetime64[ns]")
    out = out.drop(columns="_NOT_ISSUED")
 
    # A8: the producer gets the earliest due date of its consumers (several levels).
    if USE_SEMI_RULE:
        wo = out.drop_duplicates("WORKORDER_BASE_ID").set_index("WORKORDER_BASE_ID")
        due = pd.to_datetime(wo["WO_OWN_WANT_DATE"])
        links = pd.DataFrame([(c, p) for c, t in wo["SEMI_PRODUCERS"].items() for p in t],
                             columns=["C", "P"]).drop_duplicates()
        for _ in range(10):
            c_due = links["C"].map(due)
            best = c_due.groupby(links["P"]).min()
            common = best.index.intersection(due.index)
            new = due.copy()
            new.loc[common] = pd.concat([due.loc[common], best.loc[common]], axis=1).min(axis=1)
            if new.equals(due):
                break
            due = new
        out["WO_DESIRED_WANT_DATE"] = out["WORKORDER_BASE_ID"].map(due)
        changed = int((out.drop_duplicates("WORKORDER_BASE_ID")["WO_DESIRED_WANT_DATE"]
                       != out.drop_duplicates("WORKORDER_BASE_ID")["WO_OWN_WANT_DATE"]).sum())
    else:
        changed = 0
 
    if not (has_status or has_qty):
        a15_note = ", rule off: query 11 has neither REQUIREMENT_STATUS nor REQUIRED_QTY / ISSUED_QTY"
    elif not use_a15:
        a15_note = ", rule off or before the data stand"
    else:
        a15_note = ", from " + ("REQUIREMENT_STATUS" if has_status else "ISSUED_QTY < REQUIRED_QTY (old extraction)")
    print(f"A15: {int(out['MATERIAL_NOT_BEFORE'].notna().sum())} steps wait for material "
          f"(not before {not_before:%Y-%m-%d}{a15_note})")
    print(f"A8: {int((out['SEMI_PRODUCERS'].map(len) > 0).sum())} steps wait for a semi-finished part, "
          f"{changed} work orders got an earlier due date from their consumers")
    return out
 
 
# --------------------------------------------------------------------------------------------
# Blocks on day x
# --------------------------------------------------------------------------------------------
 
def add_block_info(df, date, members=None, members_are_open=False):
    """
    Adds the blocks of the material rules (A15, A8) for day x.
 
    Columns added (at the end):
      IS_MATERIAL_BLOCKED   True if the step may not start on day x because of A15 (MATERIAL_NOT_BEFORE > day x)
      AGAIN_AVAIL_MATERIAL  first day it may start (NaT if not blocked)
      IS_SEMI_BLOCKED       True if a work order in SEMI_PRODUCERS still has an open step on day x (a step is open
                            if it has no close date or closes after day x; simulated closes of the planned steps
                            count, like in add_prev_steps; only steps in `members` are looked at)
      AGAIN_AVAIL_SEMI      day the last producer step ends (latest close date); NaT if not blocked or if a step of
                            a producer is not planned yet (then nothing is known)
 
    Uses:    columns MATERIAL_NOT_BEFORE and SEMI_PRODUCERS (see add_material_info; missing = no block),
             build_master_df (OPERATION_CLOSE_DATE).
    Args:
        df:               DataFrame with WORKORDER_BASE_ID and SEQUENCE_NO.
        date:             day x.
        members:          steps that count (default: the rows of df); the iterative planner passes remaining +
                          planned steps.
        members_are_open: True = every member counts as open, whatever its close date (the members are the open
                          steps of open_steps, which can be adjusted by an own open-steps table). Default False =
                          the close date decides; this is what the iterative planner uses.
    Returns:
        Copy of df with the four columns; existing ones are replaced.
    """
    day = pd.Timestamp(date).normalize()
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    out = df.drop(columns=["IS_MATERIAL_BLOCKED", "AGAIN_AVAIL_MATERIAL", "IS_SEMI_BLOCKED", "AGAIN_AVAIL_SEMI"],
                  errors="ignore").copy()
    members = df if members is None else members
 
    # A15: material.
    nb = (pd.to_datetime(out["MATERIAL_NOT_BEFORE"]) if "MATERIAL_NOT_BEFORE" in out.columns
          else pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]"))
    blocked = nb.notna() & (nb > day)
    out["IS_MATERIAL_BLOCKED"] = blocked.to_numpy()
    out["AGAIN_AVAIL_MATERIAL"] = nb.where(blocked)
 
    # A8: producers of semi-finished parts.
    producers = out["SEMI_PRODUCERS"] if "SEMI_PRODUCERS" in out.columns else pd.Series([()] * len(out), index=out.index)
    wanted = {p for t in producers for p in t}
    open_wo, end_wo = {}, {}
    if wanted:
        master = build_master_df()[["WORK_ORDER", "OPERATION_SEQ", "OPERATION_CLOSE_DATE"]]
        master = master[master["WORK_ORDER"].isin(wanted)]
        steps = pd.DataFrame({"WORKORDER_BASE_ID": master["WORK_ORDER"],
                              "SEQUENCE_NO": master["OPERATION_SEQ"].astype("Int64").astype(str),
                              "CLOSE": master["OPERATION_CLOSE_DATE"]})
        steps = steps.merge(members[key].drop_duplicates(), on=key, how="inner")
        by_wo = steps.groupby("WORKORDER_BASE_ID")
        if members_are_open:
            is_open = pd.Series(True, index=steps.index)
        else:
            is_open = steps["CLOSE"].isna() | (steps["CLOSE"] > day)
        open_wo = is_open.groupby(steps["WORKORDER_BASE_ID"]).any().to_dict()
        not_planned_yet = steps["CLOSE"].isna().groupby(steps["WORKORDER_BASE_ID"]).any()
        end_wo = by_wo["CLOSE"].max().where(~not_planned_yet).to_dict()
 
    is_blocked, again = [], []
    for t in producers:
        waiting_for = [p for p in t if open_wo.get(p, False)]
        is_blocked.append(bool(waiting_for))
        if waiting_for:
            ends = [end_wo.get(p, pd.NaT) for p in waiting_for]
            again.append(pd.NaT if any(pd.isna(e) for e in ends) else max(ends))
        else:
            again.append(pd.NaT)
    out["IS_SEMI_BLOCKED"] = is_blocked
    out["AGAIN_AVAIL_SEMI"] = pd.to_datetime(pd.Series(again, index=out.index))
    return out
 
 
# --------------------------------------------------------------------------------------------
# Overview: show / save
# --------------------------------------------------------------------------------------------
 
def material_table(day, show=False, save_to=None):
    """
    The open steps of one day with the material information and the blocks that follow from it.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    The steps are the open steps of that day (open_steps, with an own open-steps table if there is one). They are
    also the members for the blocks of semi-finished parts, and they count as open.
 
    Args:
        day:     the day x (anything pd.Timestamp understands).
        show:    True = print the table.
        save_to: path of an Excel file; the table is saved there (without index, SEMI_PRODUCERS as text with
                 commas). It is for looking at.
    Returns:
        DataFrame with the columns of TABLE_COLUMNS, one row per open step. SEMI_PRODUCERS is a tuple.
        The lines of add_material_info (A15, A8) and a one-line summary of the blocks are printed.
    """
    day = pd.Timestamp(day).normalize()
 
    steps = open_steps(day)
    df = pd.DataFrame({"WORKORDER_BASE_ID": steps["WORK_ORDER"].astype(str).to_numpy(),
                       "SEQUENCE_NO": steps["OPERATION_SEQ"].astype("Int64").astype(str).to_numpy(),
                       "WO_DESIRED_WANT_DATE": steps["WO_DESIRED_WANT_DATE"].to_numpy()})
 
    table = add_material_info(df, day)
    table = add_block_info(table, day, members_are_open=True)
    table.insert(2, "DATE", day)
    table = table[TABLE_COLUMNS]
 
    print(f"{day.date()}: {len(table)} open steps, {int(table['IS_MATERIAL_BLOCKED'].sum())} blocked by material, "
          f"{int(table['IS_SEMI_BLOCKED'].sum())} blocked by a semi-finished part")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(table)
    if save_to is not None:
        table.assign(SEMI_PRODUCERS=table["SEMI_PRODUCERS"].map(", ".join)).to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return table
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save the material information of the open steps of a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    args = parser.parse_args()
 
    material_table(args.day, show=args.show, save_to=args.save_to)
 