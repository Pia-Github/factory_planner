import numpy as np
import pandas as pd
import pytest
 
import first_steps
import planner as module
import step_timing
from planner import finish_iteration, number_orders, plan_iterations, prepare_step_info
 
DAY = pd.Timestamp("2026-11-02")             # a Monday: ISO week 45
NO_DATE = lambda g: pd.to_datetime(pd.Series([None] * len(g), index=g.index))
 
 
@pytest.fixture(autouse=True)
def world(monkeypatch):
    """One resource with one machine (2.1, 40 h per week); work orders A and B can be planned, C is away."""
    monkeypatch.setattr(module, "own_planned_steps", None)
    monkeypatch.setattr(module, "df_1_order_to_work_order", pd.DataFrame({
        "WORK_ORDER": ["A", "B", "C"], "PART_ID": ["PA", "PB", "PC"]}))
    monkeypatch.setattr(module, "_machine_rowids", lambda: {("20", "2.1"): 201})
    monkeypatch.setattr(module, "_active_machines", lambda: {"20": ("2.1",)})
    monkeypatch.setattr(module, "machine_week_cap", lambda resource, code, day: 40.0)
    monkeypatch.setattr(step_timing, "machine_week_cap", lambda resource, code, day: 40.0)
    monkeypatch.setattr(module, "week_capacity", lambda resource, code, wo, seq, day, n: 40.0)
    monkeypatch.setattr(module, "_resource_week_cap", lambda resource, wo, seq, day: 40.0)
    monkeypatch.setattr(module, "start_simulation", lambda date: None)
    monkeypatch.setattr(module, "add_simulated_closes", lambda steps, dates: None)
    monkeypatch.setattr(module, "stop_simulation", lambda: None)
 
    def away(g, d):
        return g.assign(IS_AWAY=g["WORKORDER_BASE_ID"].eq("C"), IS_WAITING=False,
                        AGAIN_AVAIL_EXT=NO_DATE(g), AGAIN_AVAIL_WAIT=NO_DATE(g))
 
    def earlier(g, d, members=None):
        return g.assign(PREV_STEPS=False)
 
    def blocks(g, d, members=None):
        return g.assign(IS_MATERIAL_BLOCKED=False, IS_SEMI_BLOCKED=False,
                        AGAIN_AVAIL_MATERIAL=NO_DATE(g), AGAIN_AVAIL_SEMI=NO_DATE(g))
 
    monkeypatch.setattr(module, "get_away_info", away)
    monkeypatch.setattr(module, "add_prev_steps", earlier)
    monkeypatch.setattr(module, "add_block_info", blocks)
 
    # What select_first_steps reads from the data.
    monkeypatch.setattr(first_steps, "df_1_order_to_work_order", pd.DataFrame({
        "WORK_ORDER": ["A", "B", "C"], "PART_ID": ["PA", "PB", "PC"], "PART_TYPE": ["X"] * 3,
        "WO_PURPOSE": ["Make to order"] * 3}))
    monkeypatch.setattr(first_steps, "df_2_work_order_to_operation", pd.DataFrame({
        "WORK_ORDER": ["A", "B", "C"], "OPERATION_SEQ": [10] * 3, "RESOURCE_ID": ["20"] * 3,
        "DEPARTMENT_ID": ["Mill"] * 3, "SETUP_HRS": [0.0] * 3, "RUN_HRS": [10.0] * 3}))
    monkeypatch.setattr(first_steps, "build_master_df", lambda: pd.DataFrame({
        "WORK_ORDER": ["A", "B", "C"], "OPERATION_SEQ": [10] * 3, "OPERATION_TYPE": ["M"] * 3,
        "RESOURCE_ID": ["20"] * 3, "OPERATION_CLOSE_DATE": pd.to_datetime([None] * 3), "IS_EXTERNAL": [False] * 3}))
    monkeypatch.setattr(first_steps, "_durations", lambda day: (pd.Series(dtype=float), pd.Series(dtype=float)))
    first_steps.clear_first_steps_caches()
 
 
def base_table():
    """The planning table as run.py gives it to the planner: three steps of 10 hours, due dates A < B < C."""
    df = pd.DataFrame({
        "WORKORDER_BASE_ID": ["A", "B", "C"], "SEQUENCE_NO": ["10"] * 3, "RESOURCE": ["20"] * 3,
        "RESOURCE_ROWID": [201.0] * 3, "N_MACHINES": [1] * 3, "MACHINE": [None] * 3,
        "ALLOWED_MACHINES": [("2.1",)] * 3,
        "WO_DESIRED_WANT_DATE": pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03"]),
        "CAPACITY_H": 40.0, "SETUP_HRS": 0.0, "RUN_HRS": 10.0, "TOTAL_HRS": 10.0, "DONE_QTY": 0.0,
        "PLANNING_DATE": DAY, "START_QTY": 10.0, "END_QTY": 10.0, "BOOKED_SETUP_H": 0.0, "BOOKED_RUN_H": 0.0,
        "START_MACHINE": [None] * 3, "QTY_ADJUSTMENT": 0, "NOT_TO_PLAN": False})
    df = module.get_away_info(df, DAY)
    df = module.add_prev_steps(df, DAY)
    return module.add_block_info(df, DAY)
 
 
def first_steps_of(base):
    return first_steps.select_first_steps(base, warn=False)[1]
 
 
def planned(iterations):
    """(work order, iteration, order number) of every row."""
    rows = pd.concat(iterations.values(), ignore_index=True)
    return {w: (k, o) for w, k, o in zip(rows["WORKORDER_BASE_ID"], rows["ITERATION"], rows["ORDER_NO"])}
 
 
def fixed_file(**changes):
    """planned_steps.xlsx / fixed: B 10 is planned in week 45 on machine 2.1, all ten columns."""
    columns = {"ROWID": [None], "WEEK_NUMBER": [45], "WEEK_YEAR": [2026], "WORKORDER_BASE_ID": ["B"],
               "SEQUENCE_NO": ["10"], "ORDER_NO": [1], "ORDER_NO_DAY": [None], "QTY_ADJUSTMENT": [0],
               "ADJUSTMENT": [None], "RESOURCE_ROWID": [201]}
    columns.update(changes)
    return pd.DataFrame(columns)
 
 
# --------------------------------------------------------------------------------------------
# Small functions
# --------------------------------------------------------------------------------------------
 
def test_finish_iteration_adds_week_iteration_and_date_after():
    """ISO week of PLANNING_DATE, ITERATION = ORDER_NO = k, DATE_AFTER one working day later (10 h at 8 h per day)."""
    reduced = pd.DataFrame({"PLANNING_DATE": [pd.Timestamp("2026-11-04")], "CAPACITY_H": [40.0], "TOTAL_HRS": [10.0]})
    result = finish_iteration(reduced, 3)
    assert result.loc[0, "WEEK_YEAR"] == 2026 and result.loc[0, "WEEK_NUMBER"] == 45
    assert result.loc[0, "ITERATION"] == 3 and result.loc[0, "ORDER_NO"] == 3
    assert result.loc[0, "DATE_AFTER"] == pd.Timestamp("2026-11-05")
 
 
def test_number_orders_counts_per_machine_and_week_by_date_then_iteration():
    """1, 2, 3 ... per RESOURCE_ROWID and week: first by day, then by iteration, then by row."""
    def rows(*data):
        return pd.DataFrame(data, columns=["RESOURCE_ROWID", "WEEK_YEAR", "WEEK_NUMBER", "PLANNING_DATE", "ORDER_NO"])
    one = rows((201, 2026, 45, "2026-11-03", 1), (202, 2026, 45, "2026-11-02", 1))
    two = rows((201, 2026, 45, "2026-11-02", 2), (201, 2026, 46, "2026-11-09", 2))
    one["PLANNING_DATE"] = pd.to_datetime(one["PLANNING_DATE"])
    two["PLANNING_DATE"] = pd.to_datetime(two["PLANNING_DATE"])
 
    result = number_orders({1: one, 2: two})
    assert list(result[1]["ORDER_NO"]) == [2, 1]          # machine 201: 11-02 (iteration 2) comes before 11-03
    assert list(result[2]["ORDER_NO"]) == [1, 1]          # the first row of week 46 starts again at 1
 
 
def test_prepare_step_info_runs_once_per_date_and_divides_the_capacity_by_the_machines(monkeypatch):
    """Rows with the same PLANNING_DATE are prepared together; CAPACITY_H = resource hours / N_MACHINES."""
    days = []
    monkeypatch.setattr(module, "get_away_info", lambda g, d: days.append(d) or g.assign(IS_AWAY=False))
    monkeypatch.setattr(module, "add_prev_steps", lambda g, d, members=None: g)
    monkeypatch.setattr(module, "add_block_info", lambda g, d, members=None: g)
    monkeypatch.setattr(module, "_resource_week_cap", lambda resource, wo, seq, day: 80.0)
    remaining = base_table().drop(columns=["IS_AWAY"])
    days.clear()                                           # base_table has called get_away_info once
    remaining["N_MACHINES"] = [2, 2, 1]
    remaining["PLANNING_DATE"] = pd.to_datetime(["2026-11-02", "2026-11-02", "2026-11-03"])
 
    result = prepare_step_info(remaining, members=remaining[["WORKORDER_BASE_ID", "SEQUENCE_NO"]])
    assert len(days) == 2                                  # two different dates
    assert list(result["CAPACITY_H"]) == [40.0, 40.0, 80.0]
 
 
# --------------------------------------------------------------------------------------------
# Whole run
# --------------------------------------------------------------------------------------------
 
def test_run_plans_the_steps_in_iterations_and_reports_the_step_that_is_away():
    """A and B follow each other on the machine in week 45; C is away and comes back as 'not planned'."""
    base = base_table()
    state = {}
    iterations, not_planned = plan_iterations(base, first_steps_of(base), DAY, state=state)
 
    assert sorted(iterations) == [1, 2]
    assert planned(iterations) == {"A": (1, 1), "B": (2, 2)}            # order numbers 1, 2 on the machine in week 45
    rows = pd.concat(iterations.values(), ignore_index=True)
    assert (rows["RESOURCE_ROWID"] == 201).all() and (rows["WEEK_NUMBER"] == 45).all()
    assert list(rows["MACHINE"]) == ["2.1", "2.1"]
    assert list(rows["CAP_AFTER"]) == [30.0, 20.0]                       # 40 h week, 10 h per step
    assert list(not_planned["WORKORDER_BASE_ID"]) == ["C"] and list(not_planned["REASON"]) == ["work order away"]
    assert state["status"] == "completed" and state["error"] is None
 
 
def test_run_stops_at_max_rounds_and_can_be_resumed():
    """max_rounds=0 plans only iteration 1; with resume the run continues from the state."""
    base = base_table()
    state = {}
    iterations, not_planned = plan_iterations(base, first_steps_of(base), DAY, max_rounds=0, state=state)
    assert sorted(iterations) == [1] and state["status"] == "max_rounds"
    assert set(not_planned["REASON"]) == {"max_rounds reached"}
 
    iterations, not_planned = plan_iterations(base, first_steps_of(base), DAY, max_rounds=5, state=state, resume=True)
    assert sorted(iterations) == [1, 2] and state["status"] == "completed"
    assert list(not_planned["WORKORDER_BASE_ID"]) == ["C"]
 
 
def test_fixed_steps_come_back_as_iteration_0_and_occupy_their_machine():
    """B is fixed in week 45: it is not planned again, it keeps its place and A is planned behind it."""
    base = base_table()
    iterations, not_planned = plan_iterations(base, first_steps_of(base), DAY, fixed=fixed_file())
 
    assert sorted(iterations) == [0, 1]
    assert planned(iterations) == {"B": (0, 1), "A": (1, 2)}
    assert iterations[1].loc[iterations[1].index[0], "PLANNING_DATE"] == pd.Timestamp("2026-11-03")   # behind B (10 h)
 
 
def test_fixed_steps_are_read_from_planned_steps_xlsx_unless_an_empty_table_is_given(monkeypatch):
    """fixed=None uses the file; an empty DataFrame plans from scratch although the file exists."""
    monkeypatch.setattr(module, "own_planned_steps", fixed_file(PLANNING_DATE=[pd.Timestamp("2030-01-01")]))
    base = base_table()
 
    iterations, _ = plan_iterations(base, first_steps_of(base), DAY)
    assert sorted(iterations) == [0, 1]
    assert iterations[0]["PLANNING_DATE"].iloc[0] == DAY                # the extra column of the file is ignored
 
    iterations, _ = plan_iterations(base, first_steps_of(base), DAY, fixed=pd.DataFrame())
    assert sorted(iterations) == [1, 2]
 
 
def test_invalid_planned_steps_file_raises(monkeypatch):
    """A missing column or an empty value in a used column is an error with the names."""
    base = base_table()
    monkeypatch.setattr(module, "own_planned_steps", fixed_file().drop(columns=["ORDER_NO_DAY", "ADJUSTMENT"]))
    with pytest.raises(ValueError, match="missing columns.*ORDER_NO_DAY.*ADJUSTMENT"):
        plan_iterations(base, first_steps_of(base), DAY)
 
    monkeypatch.setattr(module, "own_planned_steps", fixed_file(ORDER_NO=[None]))
    with pytest.raises(ValueError, match="ORDER_NO.*must be filled"):
        plan_iterations(base, first_steps_of(base), DAY)