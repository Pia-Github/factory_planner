import pandas as pd
import pytest
 
import waiting_status as module
from waiting_status import get_away_info
 
DAY = pd.Timestamp("2026-11-02")
 
 
@pytest.fixture(autouse=True)
def master(monkeypatch):
    """Small master table in place of the real one, fixed typical durations, no own file, empty caches."""
    rows = [
        # WORK_ORDER, step, type, resource, closed, external
        ("A", 10, "M",   "10",  "2026-10-28", False),   # closed on 28.10
        ("A", 20, "E X", "30",  None,         True),    # subcontracted, open: away until 28.10 + 7 days = 04.11
        ("A", 30, "M",   "10",  None,         False),
        ("B", 10, "M",   "10",  None,         False),   # not closed: the product has not left yet
        ("B", 20, "E X", "30",  None,         True),
        ("C", 10, "M",   "10",  "2026-10-30", False),
        ("C", 20, "M",   "402", None,         False),   # on a time resource: waiting until 30.10 + 3 days = 02.11
    ]
    df = pd.DataFrame(rows, columns=["WORK_ORDER", "OPERATION_SEQ", "OPERATION_TYPE", "RESOURCE_ID",
                                     "OPERATION_CLOSE_DATE", "IS_EXTERNAL"])
    df["OPERATION_CLOSE_DATE"] = pd.to_datetime(df["OPERATION_CLOSE_DATE"])
    df["WO_CREATE_DATE"] = pd.Timestamp("2026-10-01")
    monkeypatch.setattr(module, "build_master_df", lambda: df)
    monkeypatch.setattr(module, "get_subcontract_durations", lambda day: pd.Series({"E X": 7.0}))
    monkeypatch.setattr(module, "get_unplanned_resource_times", lambda day: pd.Series({"402": 3.0}))
    monkeypatch.setattr(module, "own_waiting_status", None)
    module.clear_waiting_caches()
    return df
 
 
def steps(*pairs):
    """Table of steps (work order, sequence number as text) like the planner passes it."""
    return pd.DataFrame(pairs, columns=["WORKORDER_BASE_ID", "SEQUENCE_NO"])
 
 
def own(**columns):
    """Own file as data.py would load it; columns that are not given stay empty."""
    n = len(columns["WORKORDER_BASE_ID"])
    table = {c: [None] * n for c in module.OWN_KEYS + module.VALUE_COLUMNS}
    table.update(columns)
    return pd.DataFrame(table)
 
 
def test_work_order_is_away_until_previous_close_plus_duration():
    """Subcontracted step open, step before closed: away until close date + typical days, not after."""
    df = steps(("A", "20"))
    away = get_away_info(df, DAY).iloc[0]
    assert away["IS_AWAY"] and away["EXT_TIME"] == 7
    assert away["AGAIN_AVAIL_EXT"] == pd.Timestamp("2026-11-04")
    assert not get_away_info(df, "2026-11-04").iloc[0]["IS_AWAY"]
 
 
def test_step_before_not_closed_means_not_away():
    """The product has not left yet if the step before the subcontracted step is still open."""
    assert not get_away_info(steps(("B", "20")), DAY).iloc[0]["IS_AWAY"]
 
 
def test_flag_is_valid_for_the_whole_work_order():
    """All rows of the work order get the flag; the typical days only belong to the step itself."""
    result = get_away_info(steps(("A", "20"), ("A", "30")), DAY).set_index("SEQUENCE_NO")
    assert result["IS_AWAY"].all()
    assert result.loc["20", "EXT_TIME"] == 7 and pd.isna(result.loc["30", "EXT_TIME"])
 
 
def test_time_resource_means_waiting_not_away():
    """A step on a resource planned by time makes the work order waiting, not away."""
    result = get_away_info(steps(("C", "20")), "2026-11-01").iloc[0]
    assert result["IS_WAITING"] and not result["IS_AWAY"]
    assert result["AGAIN_AVAIL_WAIT"] == pd.Timestamp("2026-11-02")
 
 
def test_own_value_replaces_calculated_value_for_the_work_order(monkeypatch):
    """A filled own value wins for every row of the work order; empty values stay calculated."""
    monkeypatch.setattr(module, "own_waiting_status", own(
        WORKORDER_BASE_ID=["A"], SEQUENCE_NO=["30"], DATE=["2026-11-02"],
        IS_AWAY=[False], AGAIN_AVAIL_WAIT=["2026-11-10"]))
    result = get_away_info(steps(("A", "20"), ("A", "30")), DAY)
    assert not result["IS_AWAY"].any()                                         # own value
    assert (result["AGAIN_AVAIL_WAIT"] == pd.Timestamp("2026-11-10")).all()    # own value
    assert result["EXT_TIME"].iloc[0] == 7                                     # not given: calculated
    assert get_away_info(steps(("A", "20")), "2026-11-03").iloc[0]["IS_AWAY"]  # other day: calculated
 
 
def test_own_file_with_missing_date_or_conflict_raises(monkeypatch):
    """DATE is required, and two steps of a work order must not contradict each other on one day."""
    monkeypatch.setattr(module, "own_waiting_status", own(
        WORKORDER_BASE_ID=["A"], SEQUENCE_NO=["20"], IS_AWAY=[True]))
    with pytest.raises(ValueError, match="DATE is required"):
        module._own_status()
 
    module.clear_waiting_caches()
    monkeypatch.setattr(module, "own_waiting_status", own(
        WORKORDER_BASE_ID=["A", "A"], SEQUENCE_NO=["20", "30"], DATE=["2026-11-02"] * 2, IS_AWAY=[True, False]))
    with pytest.raises(ValueError, match="different values of IS_AWAY"):
        module._own_status()
 
 
def test_table_saves_only_when_asked_and_shows_the_source(monkeypatch, tmp_path):
    """waiting_status_table writes an Excel file only with save_to; SOURCE tells where the values come from."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "open_steps", lambda day: pd.DataFrame(
        {"WORK_ORDER": ["A", "B"], "OPERATION_SEQ": [20, 20]}))
    monkeypatch.setattr(module, "own_waiting_status", own(
        WORKORDER_BASE_ID=["B"], SEQUENCE_NO=["20"], DATE=["2026-11-02"], IS_AWAY=[True]))
 
    table = module.waiting_status_table(DAY)
    assert list(tmp_path.iterdir()) == []
    assert dict(zip(table["WORKORDER_BASE_ID"], table["SOURCE"])) == {"A": "calculated", "B": "own table"}
 
    target = tmp_path / "waiting.xlsx"
    module.waiting_status_table(DAY, save_to=target)
    assert len(pd.read_excel(target)) == 2