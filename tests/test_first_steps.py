import numpy as np
import pandas as pd
import pytest
 
import first_steps as module
from first_steps import reduce_first_steps, select_first_steps, started_steps
 
DAY = pd.Timestamp("2026-11-02")
DUE = pd.Timestamp("2026-12-01")
 
 
@pytest.fixture(autouse=True)
def tables(monkeypatch):
    """Small tables in place of the real ones, no typical durations, no setting in the environment, empty caches."""
    monkeypatch.delenv("PLANNER_SHORTEST_FIRST", raising=False)
    monkeypatch.delenv("PLANNER_HOURS_PER_DAY", raising=False)
    monkeypatch.setattr(module, "df_1_order_to_work_order", pd.DataFrame({
        "WORK_ORDER": ["S", "L", "P", "Q"], "PART_ID": ["PS", "PL", "PP", "PQ"],
        "PART_TYPE": ["X"] * 4, "WO_PURPOSE": ["Make to order", "Make to order", "Make to stock", "Make to order"]}))
    monkeypatch.setattr(module, "df_2_work_order_to_operation", pd.DataFrame({
        "WORK_ORDER": ["S", "L", "L", "P", "Q"], "OPERATION_SEQ": [10, 10, 20, 10, 10],
        "RESOURCE_ID": ["5", "5", "6", "5", "5"], "DEPARTMENT_ID": ["Mill", "Mill", "Mill", "Mill", "Mill"],
        "SETUP_HRS": [0.0, 0.0, 0.0, 0.0, 0.0], "RUN_HRS": [5.0, 5.0, 20.0, 5.0, 5.0]}))
    monkeypatch.setattr(module, "build_master_df", lambda: pd.DataFrame({
        "WORK_ORDER": ["S", "L", "L", "P", "Q"], "OPERATION_SEQ": [10, 10, 20, 10, 10],
        "OPERATION_TYPE": ["M"] * 5, "RESOURCE_ID": ["5", "5", "6", "5", "5"],
        "OPERATION_CLOSE_DATE": pd.to_datetime([None] * 5), "IS_EXTERNAL": [False] * 5}))
    monkeypatch.setattr(module, "_durations", lambda day: (pd.Series(dtype=float), pd.Series(dtype=float)))
    module.clear_first_steps_caches()
 
 
def steps(rows):
    """Prepared planning table: (work order, step, resource, machines, due date, allowed machines) per step."""
    df = pd.DataFrame(rows, columns=["WORKORDER_BASE_ID", "SEQUENCE_NO", "RESOURCE", "N_MACHINES",
                                     "WO_DESIRED_WANT_DATE", "ALLOWED_MACHINES"])
    return df.assign(PLANNING_DATE=DAY, CAPACITY_H=40.0, TOTAL_HRS=5.0, IS_AWAY=False, IS_WAITING=False,
                     PREV_STEPS=False, IS_MATERIAL_BLOCKED=False, IS_SEMI_BLOCKED=False)
 
 
def chosen(table):
    return list(table["WORKORDER_BASE_ID"])
 
 
def test_started_step_is_first_and_a_second_started_step_on_the_same_machine_waits():
    """Started = hours booked; of two started steps pinned to one machine only the earlier due date goes now."""
    df = steps([("S", "10", "5", 1, DUE, ("5.1",)), ("L", "10", "5", 1, DUE + pd.Timedelta(days=5), ("5.1",)),
                ("P", "10", "5", 1, DUE, ())])
    df["BOOKED_RUN_H"] = [2.0, 1.0, 0.0]
    df["BOOKED_SETUP_H"] = 0.0
    started, defer = started_steps(df)
    assert list(started) == [True, True, False]
    assert list(defer) == [False, True, False]
    assert not started_steps(df.drop(columns=["BOOKED_RUN_H", "BOOKED_SETUP_H"]))[0].any()
 
 
def test_only_steps_that_can_start_are_selected_and_a_started_step_ignores_most_blocks():
    """Away, waiting, earlier step open, material and semi-finished blocks keep a step out; a started step ignores all
    but away."""
    df = steps([("S", "10", "5", 3, DUE, ()), ("L", "10", "5", 3, DUE, ()), ("P", "10", "5", 3, DUE, ()),
                ("Q", "10", "5", 3, DUE, ())])
    df["IS_AWAY"] = [False, True, False, False]
    df["PREV_STEPS"] = [False, False, True, True]
    df["BOOKED_RUN_H"] = [0.0, 3.0, 0.0, 3.0]                   # L (away) and Q (earlier step open) are started
    df["BOOKED_SETUP_H"] = 0.0
 
    first_step, _ = select_first_steps(df, warn=False)
    assert sorted(chosen(first_step)) == ["Q", "S"]             # S can start, Q is started; L away, P blocked
    assert list(first_step.set_index("WORKORDER_BASE_ID").loc[["S"], "CAP_AFTER"]) == [35.0]   # 40 h - 5 h
 
 
def test_a_resource_gets_as_many_steps_as_it_has_machines():
    """Reduced to the number of machines, ranked by due date."""
    df = steps([("S", "10", "5", 2, DUE + pd.Timedelta(days=2), ()), ("L", "10", "5", 2, DUE, ()),
                ("P", "10", "5", 2, DUE + pd.Timedelta(days=1), ())])
    _, reduced = select_first_steps(df, warn=False)
    assert dict(zip(reduced["WORKORDER_BASE_ID"], reduced["PRIORITY"])) == {"L": 1, "P": 2}     # S is cut off
 
 
def test_same_due_date_is_decided_by_setup_purpose_and_remaining_duration():
    """Same due date: no new setup first, then make to order before make to stock, then the shorter remaining duration."""
    base = steps([("S", "10", "5", 1, DUE, ("5.1",)), ("L", "10", "5", 1, DUE, ("5.1",)),
                  ("P", "10", "5", 1, DUE, ("5.1",))])
    assert chosen(reduce_first_steps(base, last_part={"5.1": "PP"})) == ["P"]        # P ran last on the machine: no setup
    assert chosen(reduce_first_steps(base)) == ["S"]                                  # P is make to stock; S needs 5 h, L 25 h
    assert chosen(reduce_first_steps(base, shortest_first=False)) == ["L"]            # the longer work order first
 
 
def test_settings_argument_beats_environment_beats_default(monkeypatch):
    """shortest_first and hours_per_day: argument, then environment variable, then default; wrong values raise."""
    assert module._shortest_first() is True and module._hours_per_day() == 8
    monkeypatch.setenv("PLANNER_SHORTEST_FIRST", "false")
    monkeypatch.setenv("PLANNER_HOURS_PER_DAY", "6")
    assert module._shortest_first() is False and module._hours_per_day() == 6
    assert module._shortest_first(True) is True and module._hours_per_day(10) == 10
 
    base = steps([("S", "10", "5", 1, DUE, ("5.1",)), ("L", "10", "5", 1, DUE, ("5.1",))])
    assert chosen(reduce_first_steps(base)) == ["L"]                                  # the environment turns the order round
 
    monkeypatch.setenv("PLANNER_SHORTEST_FIRST", "maybe")
    with pytest.raises(ValueError, match="PLANNER_SHORTEST_FIRST"):
        module._shortest_first()
    monkeypatch.setenv("PLANNER_HOURS_PER_DAY", "0")
    with pytest.raises(ValueError, match="hours_per_day"):
        module._hours_per_day()
 
 
def test_table_has_the_chosen_steps_and_saves_only_when_asked(monkeypatch, tmp_path):
    """first_steps_table: one row per chosen step, sorted by resource and priority; a file only with save_to."""
    monkeypatch.chdir(tmp_path)
    table = steps([("S", "10", "5", 1, DUE, ()), ("L", "10", "5", 1, DUE + pd.Timedelta(days=3), ()),
                   ("P", "10", "5", 1, DUE, ())])
    table.loc[2, "RESOURCE"] = "6"
    for name in ["build_planning_table", "add_material_info", "get_away_info", "add_prev_steps", "add_block_info"]:
        monkeypatch.setattr(module, name, lambda df, *args, **kwargs: df)
    monkeypatch.setattr(module, "build_planning_table", lambda day: table)
 
    result = module.first_steps_table(DAY)
    assert list(result.columns) == module.TABLE_COLUMNS
    assert chosen(result) == ["S", "P"]                                               # resource 5: S before L; resource 6: P
    assert list(result["PRIORITY"]) == [1, 1]
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "first_steps.xlsx"
    module.first_steps_table(DAY, save_to=target)
    assert len(pd.read_excel(target)) == 2