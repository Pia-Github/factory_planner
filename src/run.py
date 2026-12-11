"""
run.py
======
The whole run: builds the planning table of a day, selects the first steps, plans all steps in iterations
(planner.py) and puts the result into one table.
 
Function map
------------
run_command(day)                       what make run does: run(day) and save the result (cache.py)
run(day)                               the whole run -> (result_df, not_planned, state, plan_full_df, steps_df)
    build_planning_table(day)          the open steps of the day (planning_table.py, with planning_table.xlsx if any)
    add_material_info / add_block_info material and semi-finished parts (material.py)
    get_away_info                      steps at a subcontractor / waiting (waiting_status.py)
    add_prev_steps                     earlier steps still open (previous_steps.py)
    select_first_steps                 first steps of iteration 1 (first_steps.py)
    plan_iterations                    iterations 1 ... X (planner.py)
 
Input
-----
Everything comes from the modules above. Optional own files in the data folder (planning_table.xlsx,
planned_steps.xlsx, ...) are read there, not here. With use_file_as_is (--use-file-as-is) planning_table.xlsx is
used as it is (see planning_table.py).
 
Settings (environment variables or .env, see the README; a function argument beats them)
-----------------------------------------------------------------------------------------
PLANNER_MAX_ROUNDS                 safety limit for the number of rounds, whole number >= 0 (default 1500)
PLANNER_WEEKS_IN_ADVANCE           planning horizon in weeks, number >= 0; not set = no horizon
 
Times
-----
run prints the seconds of every step after the planner has finished (planning table, material, away / waiting, earlier
steps, blocks, first steps, planner). The time for loading the tables is not part of it: data.py logs it when the
tables are loaded.
 
Saved result
------------
make run saves the result in .cache/last_run.pkl (cache.py). make validation and make export use this file and do not
plan again. run(day) in Python does not save anything.
 
Result
------
result_df      one row per planned piece of a step; the columns RESULT_COLUMNS (planner.py) and MARK_COLUMNS
not_planned    the steps that could not be planned, with the reason
state          status of the run: state["status"] is "completed", "max_rounds" or "aborted"; state["error"] holds
               the error of an aborted run
plan_full_df   the same rows as result_df with all columns of the planner (for validation.py)
steps_df       the planning table the run started from: one row per open step (for validation.py)
 
Continue an aborted run (Python / notebook only, state stays in memory)
-----------------------------------------------------------------------
    state = {}
    result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02", state=state)
    # state["status"] == "max_rounds" or "aborted": do not run the lines above again, but:
    result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02", state=state, resume=True,
                                                                max_rounds=3000)
The same day (and the same data) has to be used. The state is lost when the kernel restarts or the script ends.
"""
import os
import time
 
import numpy as np
import pandas as pd
 
from cache import save_run
from first_steps import select_first_steps
from material import add_block_info, add_material_info
from planner import RESULT_COLUMNS, plan_iterations
from planning_table import build_planning_table
from previous_steps import add_prev_steps
from waiting_status import get_away_info
 
DEFAULT_MAX_ROUNDS = 1500              # PLANNER_MAX_ROUNDS
MARK_COLUMNS = ["NOT_TO_PLAN", "NOT_TO_PLAN_REASON"]
 
 
# --------------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------------
 
def _max_rounds(argument=None):
    """Number of rounds at most: the argument if given, else PLANNER_MAX_ROUNDS, else 1500."""
    if argument is not None:
        rounds = argument
    else:
        raw = os.environ.get("PLANNER_MAX_ROUNDS", "").strip()
        if not raw:
            return DEFAULT_MAX_ROUNDS
        try:
            rounds = int(raw)
        except ValueError:
            raise ValueError(f"Environment variable PLANNER_MAX_ROUNDS must be a whole number, got {raw!r}") from None
    if int(rounds) != rounds or rounds < 0:
        raise ValueError(f"max_rounds must be a whole number >= 0, got {rounds} (argument or PLANNER_MAX_ROUNDS)")
    return int(rounds)
 
 
def _weeks_in_advance(argument=None):
    """Horizon in weeks: the argument if given, else PLANNER_WEEKS_IN_ADVANCE, else None (no horizon)."""
    if argument is not None:
        weeks = argument
    else:
        raw = os.environ.get("PLANNER_WEEKS_IN_ADVANCE", "").strip()
        if not raw:
            return None
        try:
            weeks = float(raw)
        except ValueError:
            raise ValueError(f"Environment variable PLANNER_WEEKS_IN_ADVANCE must be a number, got {raw!r}") from None
    if not weeks >= 0:
        raise ValueError(f"weeks_in_advance must be a number >= 0, got {weeks} (argument or PLANNER_WEEKS_IN_ADVANCE)")
    return weeks
 
 
# --------------------------------------------------------------------------------------------
# Result table
# --------------------------------------------------------------------------------------------
 
def full_plan_table(iterations):
    """All iterations in one table with all columns of the planner (empty table if there is no iteration)."""
    if iterations:
        return pd.concat(iterations.values(), ignore_index=True)
    return pd.DataFrame()
 
 
def result_table(plan_full_df):
    """The plan with the columns RESULT_COLUMNS and MARK_COLUMNS, QTY_ADJUSTMENT as whole numbers."""
    result_df = plan_full_df.reindex(columns=RESULT_COLUMNS + MARK_COLUMNS).copy()
    result_df["QTY_ADJUSTMENT"] = result_df["QTY_ADJUSTMENT"].round().astype("Int64")
    return result_df
 
 
# --------------------------------------------------------------------------------------------
# Run
# --------------------------------------------------------------------------------------------
 
def run(day, show=False, max_rounds=None, weeks_in_advance=None, seed=0, state=None, resume=False,
        use_file_as_is=False):
    """
    The whole run for one day. Nothing is shown unless you ask for it (show); a one-line summary is always printed.
 
    Like in first_steps_table all steps of the planning table count as members and as open in iteration 1, so
    changes in open_steps.xlsx take effect. Steps that the human planner has planned already are read from
    planned_steps.xlsx if it exists (see planner.py).
 
    Args:
        day:              the day x (anything pd.Timestamp understands).
        show:             True = print result_df and not_planned.
        max_rounds:       safety limit for the rounds (argument, else PLANNER_MAX_ROUNDS, else 1500).
        weeks_in_advance: planning horizon in weeks (argument, else PLANNER_WEEKS_IN_ADVANCE, else no horizon).
        seed:             start value of the random choice between equal steps.
        state:            dict that is filled during the run; pass state={} to be able to resume.
        resume:           True = continue the run stored in state (same day and data, raise max_rounds).
        use_file_as_is:   True = use planning_table.xlsx as it is (see planning_table.py).
    Returns:
        (result_df, not_planned, state, plan_full_df, steps_df). state is the dict passed in (a new one if None).
    """
    day = pd.Timestamp(day).normalize()
    max_rounds = _max_rounds(max_rounds)
    weeks_in_advance = _weeks_in_advance(weeks_in_advance)
    if state is None:
        state = {}
 
    times = {}
 
    def timed(name, function, *args, **kwargs):
        """Calls function and notes the seconds it took under name."""
        start = time.perf_counter()
        result = function(*args, **kwargs)
        times[name] = time.perf_counter() - start
        return result
 
    table = timed("planning table", build_planning_table, day, use_file_as_is=use_file_as_is)
    table = timed("material", add_material_info, table, day)
    table = timed("away / waiting", get_away_info, table, day)
    table = timed("earlier steps", add_prev_steps, table, day, members_are_open=True)
    table = timed("blocks", add_block_info, table, day, members_are_open=True)
    _, first_step_reduced = timed("first steps", select_first_steps, table, warn=False,
                                  rng=np.random.default_rng(seed))
 
    iterations, not_planned = timed("planner", plan_iterations, table, first_step_reduced, day,
                                    max_rounds=max_rounds, weeks_in_advance=weeks_in_advance, seed=seed,
                                    state=state, resume=resume, fixed=None)
    plan_full_df = full_plan_table(iterations)
    result_df = result_table(plan_full_df)
 
    error = state.get("error")
    print(f"{day.date()}: {len(iterations)} iterations -> {len(result_df)} rows, {len(not_planned)} steps not "
          f"planned, status: {state.get('status')}" + (f" ({error})" if error else ""))
 
    print("seconds: " + ", ".join(f"{name} {seconds:.1f}" for name, seconds in times.items())
          + f" (loading the tables is logged by data.py; total {sum(times.values()):.1f})")
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250):
            print(result_df)
            print("not planned:")
            print(not_planned)
    return result_df, not_planned, state, plan_full_df, table
 
 
def run_command(day, show=False, seed=0, use_file_as_is=False, cache_path=None):
    """
    What make run does: run(day) with the settings from the environment, then the result is saved (cache.py) for
    make validation and make export.
 
    Args:
        day, show, seed, use_file_as_is: see run.
        cache_path: file for the result; default .cache/last_run.pkl.
    Returns:
        The same five values as run.
    """
    output = run(day, show=show, seed=seed, use_file_as_is=use_file_as_is)
    result_df, not_planned, state, plan_full_df, steps_df = output
    settings = {"seed": seed, "use_file_as_is": use_file_as_is, "max_rounds": _max_rounds(),
                "weeks_in_advance": _weeks_in_advance()}
    path = save_run(day, result_df, not_planned, state, plan_full_df, steps_df, settings, path=cache_path)
    print(f"saved: {path} - next: make validation or make export")
    return output
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Plan all open steps of a day.")
    parser.add_argument("--day", required=True, help="day x, e.g. 2026-11-02")
    parser.add_argument("--show", action="store_true", help="print the result and the steps not planned")
    parser.add_argument("--seed", type=int, default=0, help="start value of the random choice (default 0)")
    parser.add_argument("--use-file-as-is", action="store_true", help="use planning_table.xlsx as it is")
    args = parser.parse_args()
 
    run_command(args.day, show=args.show, seed=args.seed, use_file_as_is=args.use_file_as_is)