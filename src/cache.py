"""
cache.py
========
The result of the last run (make run) is saved in a file, so that make validation and make export can use it
without planning again.
 
Function map
------------
save_run(...)                          saves the result of a run (run.py)
load_run()                             loads it (validation.py, export.py)
describe_run(cached)                   one text: day and time of the run, status
 
File
----
.cache/last_run.pkl in the current folder (the project folder with make). Every run replaces the file. The folder
.cache/ must be in .gitignore. The file is a pickle: it holds the tables unchanged, but it can only be read with
the same pandas version and it is not meant to be passed on. If it cannot be read, run `make run` again.
 
Content (dict): day, run_at (time of the run), settings (seed, use_file_as_is, max_rounds, weeks_in_advance),
status (state["status"], and state["error"] if there is one), result_df, not_planned, plan_full_df, steps_df.
The full state of the run (iterations for resuming) is not saved.
 
The file is not checked against the data: if an Excel file or a setting changes after the run, the plan is out of
date and make run has to be repeated. describe_run says from when the plan is.
"""
import pickle
from pathlib import Path
 
import pandas as pd
 
CACHE_PATH = Path(".cache") / "last_run.pkl"
VERSION = 1
 
 
def save_run(day, result_df, not_planned, state, plan_full_df, steps_df, settings=None, path=None):
    """
    Saves the result of a run (the content is described in the module docstring).
 
    Args:
        day:          the day x of the plan.
        result_df, not_planned, state, plan_full_df, steps_df: the output of run().
        settings:     dict of the settings of the run (seed, use_file_as_is, max_rounds, weeks_in_advance).
        path:         file to write; default CACHE_PATH.
    Returns:
        The path of the file.
    """
    path = Path(CACHE_PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cached = {
        "version": VERSION,
        "day": pd.Timestamp(day).normalize(),
        "run_at": pd.Timestamp.now().floor("s"),
        "settings": dict(settings or {}),
        "status": {"status": state.get("status"), "error": state.get("error")},
        "result_df": result_df,
        "not_planned": not_planned,
        "plan_full_df": plan_full_df,
        "steps_df": steps_df,
    }
    with open(path, "wb") as file:
        pickle.dump(cached, file)
    return path
 
 
def load_run(path=None):
    """
    Loads the result of the last run.
 
    Args:
        path: file to read; default CACHE_PATH.
    Returns:
        dict, see the module docstring.
    Raises:
        FileNotFoundError if there is no file (no run yet); ValueError if it cannot be read.
    """
    path = Path(CACHE_PATH if path is None else path)
    if not path.exists():
        raise FileNotFoundError(f"No plan found ({path}). Run 'make run' first.")
    try:
        with open(path, "rb") as file:
            cached = pickle.load(file)
        if cached.get("version") != VERSION:
            raise ValueError("other version")
    except Exception as error:
        raise ValueError(f"The saved plan {path} cannot be read ({error}). Run 'make run' again.") from error
    return cached
 
 
def describe_run(cached):
    """Text for the output: the day of the plan, time of the run and its status."""
    status = cached["status"]["status"]
    return f"plan of {cached['day']:%Y-%m-%d}, run at {cached['run_at']:%Y-%m-%d %H:%M}, status: {status}"