import pandas as pd
import pytest
 
import cache
import validation as module
from validation import plan_kpis, validate_plan, validation_tables
 
MONDAY = pd.Timestamp("2026-11-02")
 
 
@pytest.fixture(autouse=True)
def tables(monkeypatch):
    """One resource "5" with an active planning row 501 and a machine of 40 hours per week."""
    monkeypatch.setattr(module, "machine_week_cap", lambda resource, code, day: 40.0)
    monkeypatch.setattr(module, "df_1_order_to_work_order", pd.DataFrame({
        "WORK_ORDER": ["A", "B", "C"], "PART_ID": ["P1", "P1", "P2"]}))
    monkeypatch.setattr(module, "df_4_z_planning_resource", pd.DataFrame({
        "RESOURCE_ID": ["5"], "ROWID": [501], "ACTIVE_PLANNER": ["True"]}))
    monkeypatch.setattr(module, "_df2_lookup", lambda: (pd.Series({"5": "Mill"}), pd.Series(dtype=float)))
    monkeypatch.setattr(module, "_planned_steps_from_file", lambda: None)
 
 
def plan(**changes):
    """Three steps on machine 5.1, week 45: A and B are the same part, C another; one ORDER_NO per row."""
    df = pd.DataFrame({
        "WORKORDER_BASE_ID": ["A", "B", "C"], "SEQUENCE_NO": ["10", "10", "10"], "WEEK_YEAR": 2026,
        "WEEK_NUMBER": 45, "ORDER_NO": [1, 2, 3], "RESOURCE_ROWID": 501, "RESOURCE": "5", "MACHINE": "5.1",
        "TOTAL_HRS": [10.0, 10.0, 10.0], "ITERATION": [1, 2, 3], "END_QTY": 10.0, "DONE_QTY": 0.0,
        "PIECE_QTY": 10.0, "QTY_ADJUSTMENT": 0.0, "PLANNING_DATE": MONDAY,
        "DATE_AFTER": MONDAY + pd.Timedelta(days=4), "SETUP_HRS": 1.0})
    for column, value in changes.items():
        df[column] = value
    return df
 
 
def violations(summary):
    return dict(zip(summary["rule"].str.split().str[0], summary["violations"]))
 
 
def test_a_correct_plan_has_no_violations():
    summary, details = validate_plan(plan())
    assert summary["violations"].sum() == 0
    assert set(details) == set(summary["rule"])
 
 
def test_order_numbers_with_a_gap_and_capacity_above_the_weekly_hours_are_found():
    got = violations(validate_plan(plan(ORDER_NO=[1, 2, 4], TOTAL_HRS=[20.0, 20.0, 20.0]))[0])
    assert got["1"] == 1 and got["5"] == 1
 
 
def test_a_resource_row_that_is_not_active_and_wrong_quantities_are_found():
    got = violations(validate_plan(plan(RESOURCE_ROWID=999, PIECE_QTY=4.0))[0])
    assert got["2"] == 3 and got["4a"] == 3 and got["4b"] == 3
 
 
def test_a_step_in_an_earlier_week_than_its_predecessor_is_found_unless_it_was_started():
    df = pd.concat([plan().iloc[[0]].assign(WEEK_NUMBER=46),
                    plan().iloc[[0]].assign(SEQUENCE_NO="20", WEEK_NUMBER=45, ORDER_NO=1)], ignore_index=True)
    assert violations(validate_plan(df)[0])["3"] == 1
    df["BOOKED_SETUP_H"] = 0.0
    df["BOOKED_RUN_H"] = [0.0, 1.0]
    assert violations(validate_plan(df)[0])["3"] == 0
 
 
def test_fixed_rows_must_be_in_the_plan_unchanged():
    fixed = plan().iloc[[0]].assign(WEEK_NUMBER=44)
    assert violations(validate_plan(plan(), fixed=fixed)[0])["7"] == 1
    assert violations(validate_plan(plan(), fixed=plan().iloc[[0]])[0])["7"] == 0
 
 
def test_kpis_count_steps_work_orders_and_saved_setups():
    steps_df = pd.DataFrame({"WORKORDER_BASE_ID": ["A", "B", "C", "D"], "SEQUENCE_NO": ["10"] * 4,
                             "WO_DESIRED_WANT_DATE": MONDAY - pd.Timedelta(days=30)})
    not_planned = pd.DataFrame({"WORKORDER_BASE_ID": ["D"], "SEQUENCE_NO": ["10"],
                                "REASON": ["planning horizon reached"]})
    kpis = plan_kpis(plan(), not_planned, steps_df).set_index("KPI")["value"]
    assert kpis["steps in the planning table"] == 4 and kpis["steps planned"] == 3
    assert kpis["steps not planned: planning horizon"] == 1
    assert kpis["work orders completely planned"] == 3 and kpis["work orders late"] == 3
    assert kpis["first / last planned week"] == "2026-W45 / 2026-W45"
    assert kpis["setups saved (same part right after the same part)"] == 1      # B after A, both P1
    assert kpis["machine weeks above 100 %"] == 0
 
 
def test_validation_tables_read_the_fixed_steps_from_the_file_unless_given(monkeypatch):
    steps_df = pd.DataFrame({"WORKORDER_BASE_ID": ["A"], "SEQUENCE_NO": ["10"], "WO_DESIRED_WANT_DATE": MONDAY})
    not_planned = pd.DataFrame({"WORKORDER_BASE_ID": [], "SEQUENCE_NO": [], "REASON": []})
    monkeypatch.setattr(module, "_planned_steps_from_file", lambda: plan().iloc[[0]].assign(WEEK_NUMBER=44))
    rules, kpis, details = validation_tables(plan(), not_planned, steps_df)
    assert violations(rules)["7"] == 1 and list(kpis.columns) == ["KPI", "value", "comment"]
    assert violations(validation_tables(plan(), not_planned, steps_df, fixed=plan().iloc[[0]])[0])["7"] == 0
 
 
def saved_run(path, steps_df, not_planned, plan_full_df):
    cache.save_run(MONDAY, None, not_planned, {"status": "completed"}, plan_full_df, steps_df, path=path)
 
 
def test_validation_uses_the_saved_run_prints_one_line_and_saves_both_tables_on_request(tmp_path, capsys):
    steps_df = pd.DataFrame({"WORKORDER_BASE_ID": ["A", "B", "C"], "SEQUENCE_NO": ["10"] * 3,
                             "WO_DESIRED_WANT_DATE": MONDAY})
    not_planned = pd.DataFrame({"WORKORDER_BASE_ID": [], "SEQUENCE_NO": [], "REASON": []})
    path = tmp_path / "last_run.pkl"
    saved_run(path, steps_df, not_planned, plan())
    file = tmp_path / "validation.xlsx"
    module.validation(save_to=str(file), cache_path=path)
    out = capsys.readouterr().out
    assert "plan of 2026-11-02" in out and "0 of" in out and "rules violated" in out and "KPI" not in out
    assert set(pd.read_excel(file, sheet_name=None)) == {"rules", "kpis"}
 
 
def test_validation_without_a_saved_run_says_to_run_first(tmp_path):
    with pytest.raises(FileNotFoundError, match="make run"):
        module.validation(cache_path=tmp_path / "missing.pkl")