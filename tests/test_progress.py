import pandas as pd
import pytest
 
import progress as module
from progress import get_progress_info, remaining_work
 
DAY = pd.Timestamp("2026-11-04")
 
 
def ticket(work_order, seq, date, by, kind, hours, machine=None, clock_out=None, not_executed=0):
    return {"WORK_ORDER": work_order, "OPERATION_SEQ": seq, "TRANSACTION_DATE": date, "BOOKED_BY": by,
            "TICKET_TYPE": kind, "HOURS_WORKED": hours, "MACHINE_CODE": machine, "CLOCK_IN": None,
            "CLOCK_OUT": clock_out, "NOT_EXECUTED": not_executed}
 
 
@pytest.fixture(autouse=True)
def tickets(monkeypatch):
    """Small labour ticket table in place of the real one."""
    module.clear_progress_caches()
    rows = [
        ticket("A", 10, "2026-11-01", "Person", "S", 2.0),
        ticket("A", 10, "2026-11-01", "Machine", "S", 1.5, machine="1.1", clock_out="2026-11-01 10:00"),
        ticket("A", 10, "2026-11-02", "Person", "R", 3.0),
        ticket("A", 10, "2026-11-03", "Machine", "R", 3.0, machine="1.2", clock_out="2026-11-03 10:00"),
        ticket("B", 10, "2026-11-02", "Machine", "R", 4.0, machine="2.1", clock_out="2026-11-02 10:00"),
        ticket("B", 10, "2026-11-10", "Machine", "R", 9.0, machine="2.2", clock_out="2026-11-10 10:00"),   # after the day
        ticket("C", 10, "2026-11-02", "Person", "R", 5.0, not_executed=1),                               # not carried out
        ticket("D", 10, "2026-11-02", "Person", "R", -2.0),                                              # correction
    ]
    monkeypatch.setattr(module, "df_10_labor_ticket", pd.DataFrame(rows))
 
 
def test_person_hours_beat_machine_hours_and_the_latest_machine_is_the_start_machine():
    """Hours per type: the people's hours if there are any, never person plus machine; machine of the latest ticket."""
    info = get_progress_info(DAY)
    assert info.loc["A|10", "BOOKED_SETUP_H"] == 2.0                     # person 2.0, not 2.0 + 1.5
    assert info.loc["A|10", "BOOKED_RUN_H"] == 3.0                       # person 3.0, not 3.0 + 3.0
    assert info.loc["A|10", "START_MACHINE"] == "1.2"                    # latest machine ticket
 
 
def test_machine_hours_count_if_nobody_booked_time():
    """Without hours of people the hours of the machine are used."""
    info = get_progress_info(DAY)
    assert info.loc["B|10", "BOOKED_RUN_H"] == 4.0 and info.loc["B|10", "BOOKED_SETUP_H"] == 0
 
 
def test_only_tickets_up_to_the_day_count_and_not_executed_ones_are_left_out():
    """Later tickets do not count for an earlier day; NOT_EXECUTED = 1 is ignored; a negative sum counts as 0."""
    assert get_progress_info(DAY).loc["B|10", "BOOKED_RUN_H"] == 4.0
    assert get_progress_info("2026-11-12").loc["B|10", "BOOKED_RUN_H"] == 13.0       # the later ticket counts from its day
    assert "C|10" not in get_progress_info(DAY).index
    assert get_progress_info(DAY).loc["D|10", "BOOKED_RUN_H"] == 0
 
 
def test_remaining_work_is_never_negative_and_setup_is_done_when_run_is_booked():
    """Remaining run = planned - booked (at least 0); the setup is 0 as soon as run hours are booked."""
    setup, run = pd.Series([2.0, 2.0, 2.0]), pd.Series([10.0, 10.0, 10.0])
    booked_setup, booked_run = pd.Series([0.0, 1.0, 0.0]), pd.Series([0.0, 0.0, 12.0])
    rem_setup, rem_run = remaining_work(setup, run, booked_setup, booked_run)
    assert list(rem_setup) == [2.0, 1.0, 0.0]
    assert list(rem_run) == [10.0, 10.0, 0.0]
 
 
def test_table_has_one_row_per_open_step_and_saves_only_when_asked(monkeypatch, tmp_path):
    """progress_table: unbooked steps have 0 booked hours, the remaining hours follow remaining_work."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "open_steps", lambda day: pd.DataFrame({
        "WORK_ORDER": ["A", "E"], "OPERATION_SEQ": [10, 10],
        "SETUP_HRS": [2.0, 1.0], "RUN_HRS": [10.0, 4.0], "PLANNED_H": [12.0, 5.0]}))
 
    table = module.progress_table(DAY)
    assert list(table.columns) == module.TABLE_COLUMNS
    assert list(table["BOOKED_RUN_H"]) == [3.0, 0.0]
    assert list(table["REMAINING_RUN_H"]) == [7.0, 4.0]
    assert list(table["REMAINING_SETUP_H"]) == [0.0, 1.0]                # run booked on A: setup is done
    assert pd.isna(table.loc[1, "START_MACHINE"])                        # E has no booking
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "progress.xlsx"
    module.progress_table(DAY, save_to=target)
    assert len(pd.read_excel(target)) == 2