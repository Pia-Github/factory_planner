import pandas as pd
import pytest
 
import material as module
from material import add_block_info, add_material_info
 
DAY = pd.Timestamp("2026-11-04")             # a Wednesday; the data stand is the same day
NEXT_MONDAY = pd.Timestamp("2026-11-09")
 
 
@pytest.fixture(autouse=True)
def tables(monkeypatch):
    """Small tables in place of the real ones: S makes the semi-finished part PX that C consumes."""
    monkeypatch.setattr(module, "df_1_order_to_work_order", pd.DataFrame({
        "WORK_ORDER": ["S", "C", "M", "N"], "PART_ID": ["PX", "PC", "PM", "PN"],
        "WO_PURPOSE": ["Semi-finished", "Finished", "Finished", "Finished"]}))
    monkeypatch.setattr(module, "df_11_material_requirement", pd.DataFrame({
        "WORK_ORDER": ["C", "M", "N"], "OPERATION_SEQ": [10, 10, 10],
        "REQUIRED_PART_ID": ["PX", "PY", "PZ"], "REQUIREMENT_STATUS": ["R", "R", "I"]}))
    master = pd.DataFrame({"WORK_ORDER": ["S", "S", "C", "M", "N"], "OPERATION_SEQ": [10, 20, 10, 10, 10],
                           "OPERATION_CLOSE_DATE": pd.to_datetime(["2026-11-03", "2026-11-06", None, None, None])})
    monkeypatch.setattr(module, "build_master_df", lambda: master)
    monkeypatch.setattr(module, "data_stand", lambda: DAY)
 
 
def steps():
    """The steps of the planning table with their due dates."""
    return pd.DataFrame({
        "WORKORDER_BASE_ID": ["S", "S", "C", "M", "N"], "SEQUENCE_NO": ["10", "20", "10", "10", "10"],
        "WO_DESIRED_WANT_DATE": pd.to_datetime(["2026-12-10"] * 2 + ["2026-11-20", "2026-12-01", "2026-12-01"])})
 
 
def by_step(result, column):
    return {(w, s): v for w, s, v in zip(result["WORKORDER_BASE_ID"], result["SEQUENCE_NO"], result[column])}
 
 
def test_material_not_issued_waits_until_next_week():
    """A15: a step with a not issued material line (status R or F) starts next Monday at the earliest."""
    result = by_step(add_material_info(steps(), DAY), "MATERIAL_NOT_BEFORE")
    assert result[("M", "10")] == NEXT_MONDAY
    assert pd.isna(result[("N", "10")])                                   # status I: issued
    assert pd.isna(result[("C", "10")])                                   # semi-finished part follows A8, not A15
 
 
def test_material_rule_is_off_before_the_data_stand():
    """The material status is only known from the data stand on: earlier days have no A15 block."""
    result = add_material_info(steps(), DAY - pd.Timedelta(days=7))
    assert result["MATERIAL_NOT_BEFORE"].isna().all()
 
 
def test_old_extraction_uses_issued_quantity(monkeypatch):
    """Without REQUIREMENT_STATUS a line is not issued if ISSUED_QTY is below 90 % of REQUIRED_QTY."""
    monkeypatch.setattr(module, "df_11_material_requirement", pd.DataFrame({
        "WORK_ORDER": ["M", "N"], "OPERATION_SEQ": [10, 10], "REQUIRED_PART_ID": ["PY", "PZ"],
        "REQUIRED_QTY": [10, 10], "ISSUED_QTY": [5, 9.5]}))
    result = by_step(add_material_info(steps(), DAY), "MATERIAL_NOT_BEFORE")
    assert result[("M", "10")] == NEXT_MONDAY and pd.isna(result[("N", "10")])
 
 
def test_semi_finished_producer_and_earlier_due_date():
    """A8: the step knows its producer; the producer gets the earlier due date of its consumer."""
    result = add_material_info(steps(), DAY)
    assert by_step(result, "SEMI_PRODUCERS")[("C", "10")] == ("S",)
    assert by_step(result, "SEMI_PRODUCERS")[("M", "10")] == ()
    assert by_step(result, "WO_DESIRED_WANT_DATE")[("S", "10")] == pd.Timestamp("2026-11-20")
    assert by_step(result, "WO_OWN_WANT_DATE")[("S", "10")] == pd.Timestamp("2026-12-10")     # own date is kept
 
 
def test_material_block_ends_on_the_not_before_day():
    """Blocked on the days before MATERIAL_NOT_BEFORE, free from that day on."""
    info = add_material_info(steps(), DAY)
    blocked = add_block_info(info, DAY)
    assert by_step(blocked, "IS_MATERIAL_BLOCKED")[("M", "10")]
    assert by_step(blocked, "AGAIN_AVAIL_MATERIAL")[("M", "10")] == NEXT_MONDAY
    assert not by_step(add_block_info(info, NEXT_MONDAY), "IS_MATERIAL_BLOCKED")[("M", "10")]
 
 
def test_semi_block_lasts_until_the_producer_has_ended():
    """A step is blocked while the producer has an open step; free again after its last close date."""
    info = add_material_info(steps(), DAY)
    blocked = add_block_info(info, DAY)                                    # S 20 closes on 06.11.: still open
    assert by_step(blocked, "IS_SEMI_BLOCKED")[("C", "10")]
    assert by_step(blocked, "AGAIN_AVAIL_SEMI")[("C", "10")] == pd.Timestamp("2026-11-06")
    assert not by_step(add_block_info(info, "2026-11-10"), "IS_SEMI_BLOCKED")[("C", "10")]
 
 
def test_members_are_open_ignores_the_close_date():
    """With members_are_open the producer steps in the table count as open, whatever their close date."""
    info = add_material_info(steps(), "2026-11-10")
    assert not by_step(add_block_info(info, "2026-11-10"), "IS_SEMI_BLOCKED")[("C", "10")]
    assert by_step(add_block_info(info, "2026-11-10", members_are_open=True), "IS_SEMI_BLOCKED")[("C", "10")]
 
 
def test_table_saves_only_when_asked(monkeypatch, tmp_path):
    """material_table writes an Excel file only with save_to."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "open_steps", lambda day: pd.DataFrame({
        "WORK_ORDER": ["C", "M"], "OPERATION_SEQ": [10, 10],
        "WO_DESIRED_WANT_DATE": pd.to_datetime(["2026-11-20", "2026-12-01"])}))
 
    table = module.material_table(DAY)
    assert list(table.columns) == module.TABLE_COLUMNS
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "material.xlsx"
    module.material_table(DAY, save_to=target)
    assert len(pd.read_excel(target)) == 2