import numpy as np
import pandas as pd
import pytest
 
import planning_table as module
from planning_table import build_planning_df, get_missing_info
 
DAY = pd.Timestamp("2026-11-02")
 
 
@pytest.fixture(autouse=True)
def no_own_file(monkeypatch):
    """No own file and no remembered warnings, unless a test sets one."""
    module.clear_planning_caches()
    monkeypatch.setattr(module, "own_planning_table", None)
 
 
# --------------------------------------------------------------------------------------------
# Start list
# --------------------------------------------------------------------------------------------
 
def test_start_list_drops_finished_and_unwritable_steps_and_marks_the_rest(monkeypatch):
    """Finished steps and steps without an active resource row are dropped; excluded resource and no hours are marked."""
    steps = pd.DataFrame({
        "WORK_ORDER": ["A", "B", "C", "D", "E"], "OPERATION_SEQ": [10] * 5,
        "RESOURCE_ID": ["20", "20", "99", "402", "20"],
        "SETUP_HRS": [1.0, 1.0, 1.0, 1.0, 0.0], "RUN_HRS": [10.0, 5.0, 2.0, 3.0, 0.0],
        "PLANNED_H": [11.0, 6.0, 3.0, 4.0, 0.0]})
    monkeypatch.setattr(module, "open_steps", lambda day: steps)
    monkeypatch.setattr(module, "get_progress_info", lambda day: pd.DataFrame(
        {"BOOKED_SETUP_H": [1.0], "BOOKED_RUN_H": [5.0], "START_MACHINE": ["2.1"]}, index=["B|10"]))   # B: all booked
    monkeypatch.setattr(module, "df_4_z_planning_resource", pd.DataFrame({
        "RESOURCE_ID": ["20", "20", "402"], "MACHINE_CODE": ["2.2", "2.1", "4.0"], "ROWID": [102, 101, 401],
        "ACTIVE_PLANNER": ["True", "True", "True"]}))
    monkeypatch.setattr(module, "df_2_work_order_to_operation", pd.DataFrame({
        "WORK_ORDER": ["A", "D", "E"], "OPERATION_SEQ": [10, 10, 10],
        "START_QTY": [100, 10, 5], "END_QTY": [100, 10, 5]}))
 
    table = build_planning_df(DAY).set_index("WORKORDER_BASE_ID")
    assert list(table.index) == ["A", "D", "E"]                          # B finished, C has no active resource row
    assert table.loc["A", "RESOURCE_ROWID"] == 101                       # lowest machine code of the resource
    assert list(table["NOT_TO_PLAN"]) == [False, True, True]
    assert table.loc["D", "NOT_TO_PLAN_REASON"] == "resource excluded"
    assert table.loc["E", "NOT_TO_PLAN_REASON"] == "no hours"
    assert {"START_QTY", "END_QTY", "BOOKED_RUN_H", "START_MACHINE"} <= set(table.columns)
 
 
# --------------------------------------------------------------------------------------------
# Missing information
# --------------------------------------------------------------------------------------------
 
def test_missing_info_remaining_hours_done_quantity_machine_and_capacity(monkeypatch):
    """Started step: remaining hours, pieces made, stays on its machine; capacity per machine."""
    monkeypatch.setattr(module, "build_master_df", lambda: pd.DataFrame({
        "WORK_ORDER": ["A", "B"], "OPERATION_SEQ": [10, 10], "RESOURCE_ID": ["020", "30"],
        "WO_DESIRED_WANT_DATE": pd.to_datetime(["2026-12-01", "2026-12-15"])}))
    monkeypatch.setattr(module, "df_2_work_order_to_operation", pd.DataFrame({
        "WORK_ORDER": ["A", "B"], "OPERATION_SEQ": [10, 10], "SETUP_HRS": [2.0, 1.0], "RUN_HRS": [10.0, 4.0]}))
    machines = {"20": ("2.1", "2.2"), "30": ()}
    monkeypatch.setattr(module, "add_machine_info", lambda df: df.assign(
        N_MACHINES=df["RESOURCE"].map({"20": 2, "30": 1}), MACHINE=None,
        ALLOWED_MACHINES=df["RESOURCE"].map(machines)))
    monkeypatch.setattr(module, "_active_machines", lambda: machines)
    monkeypatch.setattr(module, "get_planning_info", lambda wo, seq, date: pd.DataFrame({
        "RESOURCE_CAP": [np.nan if wo == "A" else 40.0], "MACHINE_CAP": [80.0 if wo == "A" else np.nan]}))
 
    df = pd.DataFrame({"WORKORDER_BASE_ID": ["A", "B"], "SEQUENCE_NO": ["10", "10"],
                       "BOOKED_SETUP_H": [2.0, 0.0], "BOOKED_RUN_H": [5.0, 0.0],
                       "START_MACHINE": ["2.2", None], "END_QTY": [100.0, 50.0]})
    result = get_missing_info(df, DAY).set_index("WORKORDER_BASE_ID")
 
    assert list(result["RESOURCE"]) == ["20", "30"]                      # leading zero removed
    assert list(result["SETUP_HRS"]) == [0.0, 1.0]                       # run hours are booked on A: setup is done
    assert list(result["RUN_HRS"]) == [5.0, 4.0]
    assert list(result["TOTAL_HRS"]) == [5.0, 5.0]
    assert list(result["DONE_QTY"]) == [50.0, 0.0]                       # half of the run hours are booked
    assert result.loc["A", "ALLOWED_MACHINES"] == ("2.2",) and result.loc["A", "MACHINE"] == "2.2"
    assert list(result["CAPACITY_H"]) == [40.0, 40.0]                    # 80 h over 2 machines; 40 h on one machine
    assert (result["PLANNING_DATE"] == DAY).all()
 
 
# --------------------------------------------------------------------------------------------
# Own values
# --------------------------------------------------------------------------------------------
 
@pytest.fixture
def calculated(monkeypatch):
    """Three steps in place of the real calculation (start list and missing information)."""
    start = pd.DataFrame({
        "WORKORDER_BASE_ID": ["A", "A", "B"], "SEQUENCE_NO": ["10", "20", "10"],
        "WEEK_YEAR": [np.nan] * 3, "RESOURCE_ROWID": [101.0, 101.0, 102.0],
        "NOT_TO_PLAN": [False, False, False], "NOT_TO_PLAN_REASON": [None] * 3})
    monkeypatch.setattr(module, "build_planning_df", lambda day: start.copy())
    monkeypatch.setattr(module, "get_missing_info", lambda df, day: df.assign(
        RESOURCE=["20", "20", "30"], MACHINE=None, ALLOWED_MACHINES=[("2.1",)] * 3,
        WO_DESIRED_WANT_DATE=pd.to_datetime(["2026-12-01"] * 3), CAPACITY_H=[40.0] * 3,
        TOTAL_HRS=[10.0, 5.0, 8.0], PLANNING_DATE=DAY))
 
 
def own(**columns):
    """The own file as read_excel gives it: keys are text."""
    return pd.DataFrame(columns)
 
 
def test_own_value_beats_calculated_and_empty_is_calculated_and_missing_rows_are_added(monkeypatch, calculated):
    """Filled = used, empty = calculated; steps that are not in the file stay in the table."""
    monkeypatch.setattr(module, "own_planning_table", own(
        WORKORDER_BASE_ID=["A", "B"], SEQUENCE_NO=["10", "10"], TOTAL_HRS=[99.0, np.nan],
        WO_DESIRED_WANT_DATE=["2026-11-20", None], NOT_TO_PLAN=[True, np.nan], RESOURCE=["030", None]))
 
    table = module.build_planning_table(DAY).set_index(["WORKORDER_BASE_ID", "SEQUENCE_NO"])
    assert len(table) == 3                                               # A 20 is not in the file but stays
    assert table.loc[("A", "10"), "TOTAL_HRS"] == 99 and table.loc[("B", "10"), "TOTAL_HRS"] == 8
    assert table.loc[("A", "10"), "WO_DESIRED_WANT_DATE"] == pd.Timestamp("2026-11-20")
    assert table.loc[("B", "10"), "WO_DESIRED_WANT_DATE"] == pd.Timestamp("2026-12-01")
    assert list(table["NOT_TO_PLAN"]) == [True, False, False]
    assert table.loc[("A", "10"), "RESOURCE"] == "30"                    # leading zero removed
    assert table.loc[("A", "10"), "CAPACITY_H"] == 40                    # dependent columns are not calculated again
 
 
def test_plan_positions_and_machines_are_not_read(monkeypatch, calculated):
    """WEEK_YEAR, MACHINE and ALLOWED_MACHINES of the file are ignored."""
    monkeypatch.setattr(module, "own_planning_table", own(
        WORKORDER_BASE_ID=["A"], SEQUENCE_NO=["10"], WEEK_YEAR=[2027], MACHINE=["9.9"], TOTAL_HRS=[1.0]))
 
    table = module.build_planning_table(DAY).set_index(["WORKORDER_BASE_ID", "SEQUENCE_NO"])
    assert pd.isna(table.loc[("A", "10"), "WEEK_YEAR"])
    assert table.loc[("A", "10"), "MACHINE"] is None
    assert table.loc[("A", "10"), "TOTAL_HRS"] == 1
 
 
def test_steps_of_the_file_that_are_not_in_the_table_are_ignored(monkeypatch, calculated):
    """A step that is not open (not in the table) does not change the table."""
    monkeypatch.setattr(module, "own_planning_table", own(
        WORKORDER_BASE_ID=["Z"], SEQUENCE_NO=["10"], TOTAL_HRS=[1.0]))
 
    table = module.build_planning_table(DAY)
    assert len(table) == 3 and "Z" not in set(table["WORKORDER_BASE_ID"])
 
 
def complete_file(**changes):
    """A complete planning table as the human planner would upload it (as read_excel gives it)."""
    columns = {
        "WORKORDER_BASE_ID": ["A", "B"], "SEQUENCE_NO": ["10", "20"], "RESOURCE_ROWID": [101, 102],
        "RESOURCE": ["20", "30"], "N_MACHINES": [2, 1], "MACHINE": [None, None],
        "ALLOWED_MACHINES": ["2.1, 3.10", None], "WO_DESIRED_WANT_DATE": ["2026-12-01", "2026-12-15"],
        "CAPACITY_H": [40, 40], "SETUP_HRS": [1, 0], "RUN_HRS": [9, 5], "TOTAL_HRS": [10, 5], "DONE_QTY": [0, 0],
        "PLANNING_DATE": ["2026-11-02", "2026-11-02"], "START_QTY": [10, 5], "END_QTY": [10, 5],
        "BOOKED_SETUP_H": [0, 0], "BOOKED_RUN_H": [0, 0], "START_MACHINE": [None, None],
        "NOT_TO_PLAN": ["TRUE", None], "QTY_ADJUSTMENT": [0, 0]}
    columns.update(changes)
    return pd.DataFrame(columns)
 
 
def test_file_as_is_is_handed_on_without_calculation_and_only_the_types_are_converted(monkeypatch):
    """Variant 1: nothing is calculated (the calculation would fail here), types are converted, machines read."""
    def fail(*args):
        raise AssertionError("nothing may be calculated when the file is used as it is")
    monkeypatch.setattr(module, "build_planning_df", fail)
    monkeypatch.setattr(module, "get_missing_info", fail)
    monkeypatch.setattr(module, "own_planning_table", complete_file())
 
    table = module.build_planning_table(DAY, use_file_as_is=True)
    assert list(table["WORKORDER_BASE_ID"]) == ["A", "B"] and len(table) == 2      # steps are not checked
    assert list(table["ALLOWED_MACHINES"]) == [("2.1", "3.10"), ()]                # text becomes a tuple
    assert table["WO_DESIRED_WANT_DATE"].iloc[0] == pd.Timestamp("2026-12-01")
    assert list(table["NOT_TO_PLAN"]) == [True, False]                             # empty counts as FALSE
    assert list(table["TOTAL_HRS"]) == [10, 5]
 
 
def test_file_as_is_needs_the_file_and_all_columns_the_planner_uses(monkeypatch):
    """Without the file, with a missing column or with a value in the wrong format there is an error."""
    with pytest.raises(ValueError, match="does not exist"):
        module.build_planning_table(DAY, use_file_as_is=True)
 
    monkeypatch.setattr(module, "own_planning_table", complete_file().drop(columns=["CAPACITY_H", "END_QTY"]))
    with pytest.raises(ValueError, match="missing columns.*CAPACITY_H.*END_QTY"):
        module.build_planning_table(DAY, use_file_as_is=True)
 
    monkeypatch.setattr(module, "own_planning_table", complete_file(TOTAL_HRS=["ten", 5]))
    with pytest.raises(ValueError, match="TOTAL_HRS"):
        module.build_planning_table(DAY, use_file_as_is=True)
 
 
@pytest.mark.parametrize("file, message", [
    (own(WORKORDER_BASE_ID=["A"], TOTAL_HRS=[1.0]), "missing columns"),
    (own(WORKORDER_BASE_ID=["A", None], SEQUENCE_NO=["10", "20"], TOTAL_HRS=[1.0, 2.0]), "must be filled"),
    (own(WORKORDER_BASE_ID=["A", "A"], SEQUENCE_NO=["10", "10"], TOTAL_HRS=[1.0, 2.0]), "twice"),
    (own(WORKORDER_BASE_ID=["A"], SEQUENCE_NO=["10"], TOTAL_HRS=["many"]), "TOTAL_HRS"),
    (own(WORKORDER_BASE_ID=["A"], SEQUENCE_NO=["10"], NOT_TO_PLAN=["maybe"]), "TRUE or FALSE"),
])
def test_invalid_own_file_raises(monkeypatch, calculated, file, message):
    """Missing key column, empty key, the same step twice and values in the wrong format raise an error."""
    monkeypatch.setattr(module, "own_planning_table", file)
    with pytest.raises(ValueError, match=message):
        module.build_planning_table(DAY)
 
 
def test_table_shows_the_source_and_saves_only_when_asked(monkeypatch, calculated, tmp_path):
    """SOURCE is 'own table' for rows with own values; a file is written only with save_to."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "own_planning_table", own(
        WORKORDER_BASE_ID=["A", "B"], SEQUENCE_NO=["10", "10"], TOTAL_HRS=[99.0, np.nan]))
 
    table = module.planning_table(DAY)
    assert list(table["SOURCE"]) == ["own table", "calculated", "calculated"]      # B 10 has a row but no value
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "planning_table.xlsx"
    module.planning_table(DAY, save_to=target)
    saved = pd.read_excel(target, dtype={"ALLOWED_MACHINES": str})
    assert len(saved) == 3 and saved["ALLOWED_MACHINES"].iloc[0] == "2.1"