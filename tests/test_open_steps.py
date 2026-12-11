import pandas as pd
import pytest
 
import open_steps as module
from open_steps import open_steps
 
DAY = "2026-11-02"
 
 
@pytest.fixture
def master(monkeypatch):
    """Small master table in place of the real one; data stand = DAY; no own open-steps table."""
    rows = [
        # WORK_ORDER, created, closed, WO_STATUS, OPERATION_STATUS, planned h, booked h
        ("A", "2026-10-01", None,         "R", "R", 10, 4),     # open, 6 h left
        ("B", "2026-10-01", "2026-12-01", "F", "F", 5, None),   # closes after the day: still open
        ("C", "2026-10-01", "2026-10-20", "R", "R", 5, 5),      # closed before the day
        ("D", "2026-11-10", None,         "R", "R", 5, 0),      # does not exist yet on the day
        ("E", "2026-10-01", None,         "C", "R", 5, 0),      # open, but work order status C
        ("F", "2026-10-01", None,         "R", "R", 3, 8),      # more booked than planned
    ]
    df = pd.DataFrame(rows, columns=["WORK_ORDER", "WO_CREATE_DATE", "OPERATION_CLOSE_DATE",
                                     "WO_STATUS", "OPERATION_STATUS", "PLANNED_H", "BOOKED_H"])
    for col in ["WO_CREATE_DATE", "OPERATION_CLOSE_DATE"]:
        df[col] = pd.to_datetime(df[col])
    monkeypatch.setattr(module, "build_master_df", lambda: df)
    monkeypatch.setattr(module, "data_stand", lambda: pd.Timestamp(DAY))
    monkeypatch.setattr(module, "own_open_steps", None)
    return df
 
 
def own_table():
    """A minimal own open-steps table with all required columns."""
    table = pd.DataFrame({col: [None] for col in module.OPEN_STEPS_COLUMNS})
    table["WORK_ORDER"] = "X1"
    return table
 
 
def test_open_steps_follow_rules_1_and_2(master):
    """Steps not yet created or already closed on the day are left out."""
    result = open_steps(DAY, use_status=False)
    assert set(result["WORK_ORDER"]) == {"A", "B", "E", "F"}   # C closed, D not created yet
 
 
def test_status_filter_only_from_data_stand(master):
    """The status filter (R / F) applies from the data stand on, not for earlier days."""
    on_data_stand = open_steps(DAY)               # default: status filter on
    earlier_day = open_steps("2026-10-25")        # default: status filter off
    assert set(on_data_stand["WORK_ORDER"]) == {"A", "B", "F"}   # E has status C
    assert "E" in set(earlier_day["WORK_ORDER"])
 
 
def test_remaining_hours_are_never_negative(master):
    """REMAINING_H is planned minus booked hours, but never below 0."""
    remaining = open_steps(DAY, use_status=False).set_index("WORK_ORDER")["REMAINING_H"]
    assert remaining["A"] == 6
    assert remaining["B"] == 5
    assert remaining["F"] == 0
 
 
def test_nothing_is_saved_unless_asked(master, tmp_path, monkeypatch):
    """No Excel file is written unless save_to is given."""
    monkeypatch.chdir(tmp_path)
    open_steps(DAY, use_status=False)
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "out.xlsx"
    open_steps(DAY, use_status=False, save_to=target)
    assert len(pd.read_excel(target)) == 4
 
 
def test_own_table_is_used_as_is(monkeypatch):
    """An own open-steps table (open_steps.xlsx) is returned unchanged and no master table is built."""
    monkeypatch.setattr(module, "build_master_df", lambda: pytest.fail("master table must not be built"))
    monkeypatch.setattr(module, "own_open_steps", own_table())
    result = open_steps(DAY)
    assert list(result["WORK_ORDER"]) == ["X1"]
 
 
def test_own_table_with_missing_columns_raises(monkeypatch):
    """An own table without all required columns is rejected."""
    monkeypatch.setattr(module, "own_open_steps", own_table().drop(columns=["REMAINING_H"]))
    with pytest.raises(ValueError, match="missing columns"):
        open_steps(DAY)