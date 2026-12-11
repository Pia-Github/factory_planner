import pandas as pd
import pytest
 
import capacities as module
 
MONDAY = pd.Timestamp("2026-11-02")
 
 
@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """No environment variables, no own file and empty caches at the start of every test."""
    for name in ["PLANNER_RESOURCE_QUANTILE", "PLANNER_MACHINE_QUANTILE", "PLANNER_CLOSURE_QUANTILE",
                 "PLANNER_SUBCONTRACT_QUANTILE", "PLANNER_WAITING_QUANTILE", "PLANNER_SUBCONTRACT_DAYS",
                 "PLANNER_CAPACITY_WEEKS"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(module, "own_capacities", None)
    module.clear_capacity_caches()
 
 
def own(**sheets):
    """Own capacities as data.py would load them: {sheet name: DataFrame}."""
    return {name: pd.DataFrame(rows) for name, rows in sheets.items()}
 
 
def test_quantile_argument_beats_environment_beats_default(monkeypatch):
    """Order of precedence: function argument, environment variable, default in the code."""
    assert module._quantile(None, "PLANNER_RESOURCE_QUANTILE", 0.8) == 0.8
    monkeypatch.setenv("PLANNER_RESOURCE_QUANTILE", "0.6")
    assert module._quantile(None, "PLANNER_RESOURCE_QUANTILE", 0.8) == 0.6
    assert module._quantile(0.9, "PLANNER_RESOURCE_QUANTILE", 0.8) == 0.9
 
 
def test_quantile_outside_0_to_1_raises(monkeypatch):
    """A percentage like 80 instead of 0.8 is rejected."""
    monkeypatch.setenv("PLANNER_RESOURCE_QUANTILE", "80")
    with pytest.raises(ValueError, match="between 0 and 1"):
        module._quantile(None, "PLANNER_RESOURCE_QUANTILE", 0.8)
 
 
def test_fixed_subcontract_days(monkeypatch):
    """PLANNER_SUBCONTRACT_DAYS gives every subcontracted operation type the same duration."""
    steps = pd.DataFrame({"ANALYTIC_SECTION": ["Subcontracting", "Subcontracting", "Milling"],
                          "OPERATION_TYPE": ["E A", "E B", "M"]})
    monkeypatch.setattr(module, "_steps", lambda: steps)
    monkeypatch.setenv("PLANNER_SUBCONTRACT_DAYS", "7")
    durations = module.get_subcontract_durations(MONDAY)
    assert durations["E A"] == 7 and durations["E B"] == 7
    assert "M" not in durations.index
 
 
def test_own_value_beats_calculated_and_week_beats_every_week(monkeypatch):
    """Own value of a week beats the row for every week, which beats the calculated value."""
    steps = pd.DataFrame({"ANALYTIC_SECTION": ["Subcontracting"] * 2, "OPERATION_TYPE": ["E A", "E B"]})
    monkeypatch.setattr(module, "_steps", lambda: steps)
    monkeypatch.setenv("PLANNER_SUBCONTRACT_DAYS", "7")
    monkeypatch.setattr(module, "own_capacities", own(subcontract={
        "OPERATION_TYPE": ["E A", "E A"], "YEAR": [None, 2026], "WEEK": [None, 45], "DURATION_DAYS": [10, 14]}))
    assert module.get_subcontract_durations(MONDAY)["E A"] == 14                           # week 45
    assert module.get_subcontract_durations(MONDAY + pd.Timedelta(weeks=1))["E A"] == 10   # every week
    assert module.get_subcontract_durations(MONDAY)["E B"] == 7                            # calculated
 
 
def test_own_machine_capacity_is_not_reduced_by_closure_days(monkeypatch):
    """A calculated machine value is multiplied by the closure factor, an own value is final."""
    monkeypatch.setattr(module, "df_4_z_planning_resource", pd.DataFrame(
        {"RESOURCE_ID": ["10", "10"], "MACHINE_CODE": ["1", "2"], "ACTIVE_PLANNER": ["true", "true"]}))
    monkeypatch.setattr(module, "df_5_z_machine", pd.DataFrame(
        {"ROWID": [1, 2], "MACHINE_CODE": ["1", "2"], "MAX_CAP_HOURS": [40.0, 40.0]}))
    monkeypatch.setattr(module, "df_6_z_machine_weekly_hours", pd.DataFrame(
        {"MACHINE_ID": [], "YEAR": [], "WEEK": [], "PLANNED_HOURS": []}))
    monkeypatch.setattr(module, "df_7_company_closure", pd.DataFrame({"START_DATE": [], "END_DATE": []}))
    monkeypatch.setattr(module, "get_machine_closure_factor", lambda *args, **kwargs: 0.5)
    monkeypatch.setattr(module, "own_capacities", own(machines={
        "MACHINE_CODE": ["1"], "YEAR": [None], "WEEK": [None], "CAPACITY_H": [30]}))
 
    result = module.get_machine_capacities(MONDAY).set_index("MACHINE_CODE")
    assert result.loc["1", "CAPACITY_H"] == 30 and result.loc["1", "SOURCE"] == "own table"
    assert result.loc["2", "CAPACITY_H"] == 20 and result.loc["2", "SOURCE"] == "max cap"   # 40 h * 0.5
 
 
def test_own_table_with_only_year_or_week_raises(monkeypatch):
    """YEAR and WEEK must both be filled or both be empty."""
    monkeypatch.setattr(module, "own_capacities", own(waiting={
        "RESOURCE_ID": ["402"], "YEAR": [2026], "WEEK": [None], "TIME_DAYS": [5]}))
    with pytest.raises(ValueError, match="both"):
        module._own_tables()
 
 
def test_capacity_table_saves_only_when_asked(monkeypatch, tmp_path):
    """capacity_table returns four tables and writes an Excel file only with save_to."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "get_machine_capacities", lambda monday: pd.DataFrame(
        {"MACHINE_CODE": ["1"], "RESOURCE_ID": ["10"], "CAPACITY_H": [30.0], "SOURCE": ["planned hours"]}))
    monkeypatch.setattr(module, "get_resource_week_capacities", lambda monday: pd.Series(
        [40.0], index=pd.Index(["20"], name="RESOURCE_ID"), name="CAPACITY_H"))
    monkeypatch.setattr(module, "get_subcontract_durations", lambda monday: pd.Series(
        [7.0], index=pd.Index(["E A"], name="OPERATION_TYPE"), name="DURATION_DAYS"))
    monkeypatch.setattr(module, "get_unplanned_resource_times", lambda monday: pd.Series(
        [3.0], index=pd.Index(["402"], name="RESOURCE_ID"), name="TIME_DAYS"))
 
    tables = module.capacity_table(MONDAY, weeks=2)
    assert set(tables) == {"machines", "resources", "subcontract", "waiting"}
    assert len(tables["machines"]) == 2                      # one row per week
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "capacities.xlsx"
    module.capacity_table(MONDAY, weeks=2, save_to=target)
    assert set(pd.read_excel(target, sheet_name=None)) == {"machines", "resources", "subcontract", "waiting"}
 
 
def test_machine_week_cap_gives_the_hours_of_one_machine(monkeypatch):
    """The hours of one machine in the week of the day; unknown machine and no machine code give NaN."""
    monkeypatch.setattr(module, "get_machine_capacities", lambda monday: pd.DataFrame(
        {"RESOURCE_ID": ["20", "20"], "MACHINE_CODE": ["2.1", "2.2"], "CAPACITY_H": [30.0, 0.0]}))
    assert module.machine_week_cap("20", "2.1", "2026-11-04") == 30
    assert module.machine_week_cap("20", "2.2", "2026-11-04") == 0          # the machine does not work that week
    assert pd.isna(module.machine_week_cap("20", "9.9", "2026-11-04"))
    assert pd.isna(module.machine_week_cap("20", None, "2026-11-04"))
 
 
def test_week_capacity_uses_machine_hours_else_resource_average(monkeypatch):
    """The machine's own hours if known, otherwise the resource capacity divided by the number of machines."""
    monkeypatch.setattr(module, "get_machine_capacities", lambda monday: pd.DataFrame(
        {"RESOURCE_ID": ["20"], "MACHINE_CODE": ["2.1"], "CAPACITY_H": [30.0]}))
    monkeypatch.setattr(module, "_resource_week_cap", lambda resource, work_order, seq, day: 80.0)
    assert module.week_capacity("20", "2.1", "W", "10", "2026-11-04", 2) == 30
    assert module.week_capacity("20", "9.9", "W", "10", "2026-11-04", 2) == 40
 
 
def _closed_days_with_pandas(monday, closures, working_days=5):
    """The calculation as it was before the speed-up: the reference for the test below."""
    start = pd.to_datetime(closures["START_DATE"])
    end = pd.to_datetime(closures["END_DATE"])
    days = pd.date_range(monday, periods=working_days)
    return int(sum(((start <= d) & (end >= d)).any() for d in days))
 
 
def test_closed_days_gives_the_same_result_as_the_pandas_calculation():
    """Overlapping periods, a one-day period, periods with a time of day, an empty start or end, other table."""
    closures = pd.DataFrame({
        "START_DATE": pd.to_datetime(["2026-11-02 00:00", "2026-11-04 00:00", "2026-11-09 08:00", "2026-11-17 00:00",
                                      None, "2026-12-24 00:00"]),
        "END_DATE": pd.to_datetime(["2026-11-03 00:00", "2026-11-05 00:00", "2026-11-12 00:00", "2026-11-17 00:00",
                                    "2026-11-30 00:00", None])})
    for monday in pd.date_range("2026-10-26", "2027-01-04", freq="W-MON"):
        for days in (5, 7):
            assert module._closed_days(monday, closures, days) == _closed_days_with_pandas(monday, closures, days)
    other = closures.iloc[[0]]                                          # a different table is not mixed up
    assert module._closed_days(pd.Timestamp("2026-11-02"), other) == 2
    assert module._closed_days(pd.Timestamp("2026-11-02"), closures) == 4