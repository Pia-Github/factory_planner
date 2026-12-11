"""
export.py
=========
Saves the plan of a day as an Excel file: the sheet "plan" with the columns of result_df (see run.py).
 
Function map
------------
export()                               saves the plan of the last run (make run) as Excel file
    load_run()                         the saved result (cache.py)
    export_plan(result_df, day)        writes the file for a plan that exists already (use this in Python / notebook)
 
Input
-----
result_df, state                       the result of run() (run.py); make export reads it from the saved run (cache.py)
 
File
----
Default name suggested_plan_<day>.xlsx in the current folder; save_to / --save-to sets another path. An existing
file is overwritten. If the run was not complete (state["status"] is "max_rounds" or "aborted") the file holds the
plan up to the last complete round; this is said in the printed line.
 
Usage in Python / notebook (no second run needed)
-------------------------------------------------
    result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02")
    export_plan(result_df, "2026-11-02", state=state)
"""
import pandas as pd
 
from cache import describe_run, load_run
 
 
def export_plan(result_df, day, save_to=None, state=None):
    """
    Saves result_df as Excel file (sheet "plan", without index) and prints one line.
 
    Args:
        result_df: the plan (run.py).
        day:       the day x of the plan; used for the default file name.
        save_to:   path of the Excel file; default suggested_plan_<day>.xlsx in the current folder.
        state:     optional state of the run (run.py); if its status is not "completed" the printed line warns.
    Returns:
        The path of the file.
    """
    day = pd.Timestamp(day).normalize()
    path = f"suggested_plan_{day:%Y-%m-%d}.xlsx" if save_to is None else save_to
    result_df.to_excel(path, sheet_name="plan", index=False)
 
    status = None if state is None else state.get("status")
    warning = f" - WARNING: run not complete (status: {status}), plan up to the last complete round" \
        if status not in (None, "completed") else ""
    print(f"saved: {path} ({len(result_df)} rows){warning}")
    return path
 
 
def export(save_to=None, show=False, cache_path=None):
    """
    Saves the plan of the last run (make run, saved by cache.py) as Excel file (export_plan); nothing is planned again.
 
    Args:
        save_to:    path of the Excel file; default suggested_plan_<day>.xlsx in the current folder.
        show:       True = print result_df and not_planned.
        cache_path: file of the saved run; default .cache/last_run.pkl.
    Returns:
        The path of the file.
    Raises:
        FileNotFoundError if there is no saved run yet.
    """
    cached = load_run(cache_path)
    print(describe_run(cached))
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(cached["result_df"])
            print("not planned:")
            print(cached["not_planned"])
    return export_plan(cached["result_df"], cached["day"], save_to=save_to,
                       state={"status": cached["status"]["status"]})
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Save the plan of the last run (make run) as an Excel file.")
    parser.add_argument("--save-to", default=None, help="path of the Excel file (default suggested_plan_<day>.xlsx)")
    parser.add_argument("--show", action="store_true", help="print the result and the steps not planned")
    args = parser.parse_args()
 
    try:
        export(save_to=args.save_to, show=args.show)
    except FileNotFoundError as error:
        raise SystemExit(str(error))