import pandas as pd
import pytest
 
import previous_steps as module
from previous_steps import add_prev_steps
 
DAY = pd.Timestamp("2026-11-02")
 
 
@pytest.fixture(autouse=True)
def master(monkeypatch):
    """Small master table in place of the real one."""
    rows = [
        # WORK_ORDER, step, closed
        ("A", 10, "2026-10-20"),    # closed before the day
        ("A", 20, None),            # open
        ("A", 30, None),            # open
        ("B", 10, "2026-11-05"),    # closes after the day: still open on the day
        ("B", 20, None),
    ]
    df = pd.DataFrame(rows, columns=["WORK_ORDER", "OPERATION_SEQ", "OPERATION_CLOSE_DATE"])
    df["OPERATION_CLOSE_DATE"] = pd.to_datetime(df["OPERATION_CLOSE_DATE"])
    monkeypatch.setattr(module, "build_master_df", lambda: df)
    return df
 
 
def steps(*pairs):
    """Table of steps (work order, sequence number as text) like the planner passes it."""
    return pd.DataFrame(pairs, columns=["WORKORDER_BASE_ID", "SEQUENCE_NO"])
 
 
def flags(result):
    """PREV_STEPS by (work order, step)."""
    return {(w, s): f for w, s, f in zip(result["WORKORDER_BASE_ID"], result["SEQUENCE_NO"], result["PREV_STEPS"])}
 
 
def test_earlier_open_step_blocks_and_closed_step_does_not():
    """True if an earlier step is still open, False if all earlier steps are closed or there is none."""
    result = flags(add_prev_steps(steps(("A", "10"), ("A", "20"), ("A", "30")), DAY))
    assert result[("A", "10")] == False                                  # no earlier step
    assert result[("A", "20")] == False                                  # step 10 is closed
    assert result[("A", "30")] == True                                   # step 20 is open
 
 
def test_close_date_after_the_day_counts_as_open():
    """A step that closes after day x is still open on day x."""
    df = steps(("B", "10"), ("B", "20"))
    assert flags(add_prev_steps(df, DAY))[("B", "20")] == True
    assert flags(add_prev_steps(df, "2026-11-10"))[("B", "20")] == False
 
 
def test_only_members_count_as_earlier_steps():
    """An earlier open step that is not a member (e.g. subcontracted) is ignored."""
    df = steps(("A", "30"))
    members = steps(("A", "10"), ("A", "30"))                            # step 20 is not a member
    assert flags(add_prev_steps(df, DAY, members=members))[("A", "30")] == False
    assert flags(add_prev_steps(df, DAY, members=steps(("A", "20"), ("A", "30"))))[("A", "30")] == True
 
 
def test_members_are_open_ignores_the_close_date():
    """With members_are_open every member counts as open, even if the master table has a close date."""
    df = steps(("A", "10"), ("A", "20"))
    assert flags(add_prev_steps(df, DAY))[("A", "20")] == False          # step 10 is closed in the master table
    assert flags(add_prev_steps(df, DAY, members_are_open=True))[("A", "20")] == True
 
 
def test_step_not_in_master_table_is_na():
    """A step that the master table does not know gets <NA>."""
    result = add_prev_steps(steps(("A", "20"), ("A", "99")), DAY)
    assert pd.isna(flags(result)[("A", "99")])
 
 
def test_table_saves_only_when_asked(monkeypatch, tmp_path):
    """previous_steps_table writes an Excel file only with save_to; open steps are the members and count as open."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "open_steps", lambda day: pd.DataFrame(
        {"WORK_ORDER": ["A", "A"], "OPERATION_SEQ": [10, 20]}))
 
    table = module.previous_steps_table(DAY)
    assert list(table.columns) == module.TABLE_COLUMNS
    assert list(table["PREV_STEPS"]) == [False, True]                    # step 10 is a member and counts as open
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "previous_steps.xlsx"
    module.previous_steps_table(DAY, save_to=target)
    assert len(pd.read_excel(target)) == 2