"""
previous_steps.py
=================
Is an earlier step of the same work order still open on day x? A step can only start when the steps before it
in the routing are finished.
 
Function map
------------
previous_steps_table(day)          the open steps of one day with the flag PREV_STEPS (show / save)
    add_prev_steps(df, date)       adds the flag to any table of steps; used by the planner
 
Input
-----
build_master_df                    master table with one row per step (open_steps.py)
open_steps                         the open steps of a day (open_steps.py)
 
Members
-------
Only some earlier steps count: the "members". Earlier steps that are not members (e.g. subcontracted steps or
steps on resources that are not planned) are ignored. In previous_steps_table the members are the open steps of the
day, in the planner the remaining steps plus the steps planned so far.
"""
import pandas as pd
 
from open_steps import build_master_df, open_steps
 
TABLE_COLUMNS = ["WORKORDER_BASE_ID", "SEQUENCE_NO", "DATE", "PREV_STEPS"]
 
 
def add_prev_steps(df, date, members=None, members_are_open=False):
    """
    Adds the column PREV_STEPS: is an earlier step of the same work order that counts as 'member' still open on day x?
 
    A step can only start when the steps before it in the routing are finished. Only member steps are
    compared: earlier steps that are not members (e.g. subcontracted steps or steps on resources that are
    not planned) are ignored. By default the members are the rows of df. PREV_STEPS is
      True   if at least one earlier step (lower OPERATION_SEQ) of the work order is a member and open on day x,
             i.e. it has no close date or closes after day x,
      False  if no such step exists (all earlier member steps are closed, or there is none),
      <NA>   if the step is not found in the master table.
 
    Uses:    build_master_df (columns WORK_ORDER, OPERATION_SEQ, OPERATION_CLOSE_DATE).
    Args:
        df:               DataFrame with the columns WORKORDER_BASE_ID and SEQUENCE_NO (e.g. planning_df).
        date:             day x (anything pd.Timestamp understands); past days work as well.
        members:          optional DataFrame with WORKORDER_BASE_ID and SEQUENCE_NO of all steps that count as
                          earlier steps. Used by the iterative planner: remaining steps plus the steps planned so far
                          (their simulated close date decides whether they are still open).
        members_are_open: True = every member counts as open, whatever its close date (the members are the open
                          steps of open_steps, which can be adjusted by an own open-steps table). Default False =
                          the close date decides; this is what the iterative planner uses.
    Returns:
        Copy of df with the additional column PREV_STEPS (boolean). An existing PREV_STEPS
        (or the old NO_PREV_STEPS) is replaced.
    """
    day = pd.Timestamp(date).normalize()
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    df = df.drop(columns=["PREV_STEPS", "NO_PREV_STEPS"], errors="ignore")
    members = df if members is None else members
 
    # Steps of the master table, reduced to the member steps, in routing order.
    master = build_master_df()[["WORK_ORDER", "OPERATION_SEQ", "OPERATION_CLOSE_DATE"]]
    master = master[master["WORK_ORDER"].isin(df["WORKORDER_BASE_ID"].unique())]     # only the work orders of df
    steps = pd.DataFrame({
        "WORKORDER_BASE_ID": master["WORK_ORDER"],
        "SEQUENCE_NO": master["OPERATION_SEQ"].astype("Int64").astype(str),    # text, as in the output tables
        "OPERATION_SEQ": master["OPERATION_SEQ"],
        "OPERATION_CLOSE_DATE": master["OPERATION_CLOSE_DATE"],
    })
    steps = (steps.merge(members[key].drop_duplicates(), on=key, how="inner")
                  .sort_values(["WORKORDER_BASE_ID", "OPERATION_SEQ"])
                  .reset_index(drop=True))
 
    # A step is open on day x if it has no close date or closes after day x (or if the members are open by definition).
    if members_are_open:
        is_open = pd.Series(1, index=steps.index)
    else:
        is_open = (steps["OPERATION_CLOSE_DATE"].isna() | (steps["OPERATION_CLOSE_DATE"] > day)).astype(int)
 
    # Open steps before this one in the same work order: running count minus the step itself.
    open_before = is_open.groupby(steps["WORKORDER_BASE_ID"]).cumsum() - is_open
 
    flags = steps[key].assign(PREV_STEPS=(open_before > 0).astype("boolean")).drop_duplicates(key)
 
    # Attach the flag to every row of df via work order and sequence number.
    return df.merge(flags, on=key, how="left")
 
 
def previous_steps_table(day, show=False, save_to=None):
    """
    The open steps of one day with the information whether an earlier step of the work order is still open.
    Nothing is shown or saved unless you ask for it (show, save_to).
 
    The steps are the open steps of that day (open_steps, with an own open-steps table if there is one). They are
    also the members: an earlier step counts if it is in this table, and it counts as open.
 
    Args:
        day:     the day x (anything pd.Timestamp understands).
        show:    True = print the table.
        save_to: path of an Excel file; the table is saved there (without index).
    Returns:
        DataFrame with the columns of TABLE_COLUMNS, one row per open step. PREV_STEPS is True if an earlier step is
        still open, False if the step can start, <NA> if the step is not in the master table.
        A one-line summary is printed.
    """
    day = pd.Timestamp(day).normalize()
 
    steps = open_steps(day)
    df = pd.DataFrame({"WORKORDER_BASE_ID": steps["WORK_ORDER"].astype(str).to_numpy(),
                       "SEQUENCE_NO": steps["OPERATION_SEQ"].astype("Int64").astype(str).to_numpy()})
 
    table = add_prev_steps(df, day, members_are_open=True)
    table.insert(2, "DATE", day)
    table = table[TABLE_COLUMNS]
 
    flag = table["PREV_STEPS"]
    print(f"{day.date()}: {len(table)} open steps, {int(flag.eq(True).sum())} with an earlier step still open, "
          f"{int(flag.eq(False).sum())} can start, {int(flag.isna().sum())} not in the master table")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(table)
    if save_to is not None:
        table.to_excel(save_to, index=False)
        print(f"saved: {save_to}")
    return table
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Show or save which open steps have an earlier step still open.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the table")
    parser.add_argument("--save-to", default=None, help="save the table as an Excel file")
    args = parser.parse_args()
 
    previous_steps_table(args.day, show=args.show, save_to=args.save_to)