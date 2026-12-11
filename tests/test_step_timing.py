import pandas as pd
import pytest
 
import step_timing as module
from step_timing import add_date_after, split_steps
 
WEEK_HOURS = 40.0
 
 
@pytest.fixture(autouse=True)
def capacity(monkeypatch):
    """Every machine has 40 hours in every week."""
    monkeypatch.setattr(module, "machine_week_cap", lambda resource, machine, monday: WEEK_HOURS)
 
 
def steps(**changes):
    """One step on a machine, planned on Wednesday 04.11.2026 with 10 hours left in the week."""
    row = {"WORKORDER_BASE_ID": "A", "SEQUENCE_NO": "10", "RESOURCE": "20", "MACHINE": "2.1", "RESOURCE_ROWID": 1,
           "N_MACHINES": 1, "PLANNING_DATE": pd.Timestamp("2026-11-04"), "CAPACITY_H": WEEK_HOURS,
           "CAP_BEFORE": 10.0, "TOTAL_HRS": 5.0, "SETUP_HRS": 0.0, "END_QTY": 50.0, "DONE_QTY": 0.0}
    row.update(changes)
    return pd.DataFrame([row])
 
 
def test_step_that_fits_stays_in_one_row():
    """A step that fits into the rest of the week is not split and keeps its whole quantity."""
    result = split_steps(steps(TOTAL_HRS=5.0))
    assert len(result) == 1
    assert result.iloc[0]["SPLIT_PART"] == 1 and result.iloc[0]["PIECE_QTY"] == 50
    assert result.iloc[0]["PLANNING_DATE"] == pd.Timestamp("2026-11-04")
 
 
def test_step_is_split_over_the_following_weeks():
    """The rest of the week is used first, the rest starts on Monday; hours and quantities add up."""
    result = split_steps(steps(TOTAL_HRS=30.0, END_QTY=30.0))
    assert list(result["PLANNING_DATE"]) == [pd.Timestamp("2026-11-04"), pd.Timestamp("2026-11-09")]
    assert list(result["TOTAL_HRS"]) == [10.0, 20.0]
    assert list(result["PIECE_QTY"]) == [10.0, 20.0]
    assert list(result["SPLIT_PART"]) == [1, 2]
    assert list(result["QTY_ADJUSTMENT"]) == [20.0, 10.0]                  # END_QTY - PIECE_QTY
 
 
def test_full_week_moves_the_step_to_the_next_week_with_capacity():
    """If nothing is left in the week, the step starts on Monday of the next week."""
    result = split_steps(steps(CAP_BEFORE=0.0, TOTAL_HRS=5.0))
    assert len(result) == 1
    assert result.iloc[0]["PLANNING_DATE"] == pd.Timestamp("2026-11-09")
    assert result.iloc[0]["CAP_BEFORE"] == WEEK_HOURS
 
 
def test_unknown_capacity_does_not_split():
    """If the capacity is unknown (NaN) the step stays in one row."""
    result = split_steps(steps(CAPACITY_H=float("nan"), TOTAL_HRS=100.0))
    assert len(result) == 1 and result.iloc[0]["TOTAL_HRS"] == 100
 
 
def test_pieces_already_made_are_not_planned_again():
    """Only END_QTY - DONE_QTY is spread over the pieces; the pieces add up to that."""
    result = split_steps(steps(TOTAL_HRS=30.0, END_QTY=100.0, DONE_QTY=40.0))
    assert result["PIECE_QTY"].sum() == 60
    assert len(result) == 2
 
 
def test_empty_table_gives_an_empty_table():
    """Nothing to split gives an empty table with the new columns."""
    result = split_steps(steps().iloc[0:0])
    assert result.empty and {"SPLIT_PART", "PIECE_QTY", "QTY_ADJUSTMENT"} <= set(result.columns)
 
 
def test_date_after_counts_working_days_from_the_capacity():
    """10 hours per day: 5 h stays on the day, 15 h is one working day later, a weekend is skipped."""
    df = pd.DataFrame({"PLANNING_DATE": pd.to_datetime(["2026-11-10", "2026-11-10", "2026-11-13"]),
                       "CAPACITY_H": [50.0, 50.0, 50.0], "TOTAL_HRS": [5.0, 15.0, 15.0]})
    result = add_date_after(df)
    assert list(result["DATE_AFTER"]) == [pd.Timestamp("2026-11-10"), pd.Timestamp("2026-11-11"),
                                          pd.Timestamp("2026-11-16")]
 
 
def test_date_after_without_capacity_is_the_planning_date():
    """NaN or 0 capacity: nothing is known, DATE_AFTER is the planning date; an old DATE_AFTER is replaced."""
    df = pd.DataFrame({"PLANNING_DATE": pd.to_datetime(["2026-11-10", "2026-11-10"]),
                       "CAPACITY_H": [float("nan"), 0.0], "TOTAL_HRS": [100.0, 100.0],
                       "DATE_AFTER": pd.to_datetime(["2020-01-01", "2020-01-01"])})
    result = add_date_after(df)
    assert (result["DATE_AFTER"] == pd.Timestamp("2026-11-10")).all()
    assert list(result.columns).count("DATE_AFTER") == 1