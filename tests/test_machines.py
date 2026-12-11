import pandas as pd
import pytest
 
import machines as module
from machines import add_machine_info
 
DAY = "2026-11-02"
 
 
@pytest.fixture(autouse=True)
def tables(monkeypatch):
    """Small tables in place of the real ones, no own file and empty caches."""
    monkeypatch.setattr(module, "df_1_order_to_work_order", pd.DataFrame(
        {"WORK_ORDER": ["W1", "W2", "W3", "W4", "W5"], "PART_ID": ["P1", "P2", "P3", "P4", "P5"]}))
    monkeypatch.setattr(module, "df_2_work_order_to_operation", pd.DataFrame(
        {"WORK_ORDER": ["W1", "W2", "W3", "W4", "W5"], "OPERATION_SEQ": [10] * 5, "OPERATION_TYPE": ["T"] * 5}))
    monkeypatch.setattr(module, "df_4_z_planning_resource", pd.DataFrame(
        {"RESOURCE_ID": ["010", "020", "020", "020", "030", "402"],
         "MACHINE_CODE": ["1.1", "2.1", "2.2", "2.3", None, "4.1"],
         "ACTIVE_PLANNER": ["true"] * 6, "ROWID": [1, 2, 3, 4, 5, 6]}))
    monkeypatch.setattr(module, "df_8_machine_traceability", pd.DataFrame(
        {"WORK_ORDER": ["W1"], "SEQUENCE_NO": [10], "MACHINE_CODE": ["2.1"]}))
    monkeypatch.setattr(module, "own_machines", None)
    module.clear_machine_caches()
 
 
def steps(*rows):
    """Table of steps (work order, sequence number as text, resource) like the planner passes it."""
    return pd.DataFrame(rows, columns=["WORKORDER_BASE_ID", "SEQUENCE_NO", "RESOURCE"])
 
 
def own(*rows):
    """Own file as data.py would load it: one row per allowed machine."""
    return pd.DataFrame(rows, columns=["WORKORDER_BASE_ID", "SEQUENCE_NO", "MACHINE_CODE"])
 
 
def by_work_order(result, column):
    return dict(zip(result["WORKORDER_BASE_ID"], result[column]))
 
 
def test_one_machine_is_used_directly():
    """A resource with one active machine gives exactly this machine."""
    result = add_machine_info(steps(("W3", "10", "10")))
    assert result.iloc[0]["N_MACHINES"] == 1
    assert result.iloc[0]["MACHINE"] == "1.1"
    assert result.iloc[0]["ALLOWED_MACHINES"] == ("1.1",)
 
 
def test_several_machines_use_placeholder_and_history():
    """Several machines: placeholder '<RESOURCE>_any'; the history of the part limits the allowed machines."""
    result = add_machine_info(steps(("W1", "10", "20"), ("W2", "10", "20")))
    assert set(result["MACHINE"]) == {"20_any"}
    allowed = by_work_order(result, "ALLOWED_MACHINES")
    assert allowed["W1"] == ("2.1",)                                      # part P1 has run on 2.1
    assert allowed["W2"] == ("2.1", "2.2", "2.3")                         # no history: all active machines
 
 
def test_no_machine_and_time_resources_get_no_machine():
    """Resources without machine and resources planned by time (402) have no allowed machine."""
    result = add_machine_info(steps(("W4", "10", "30"), ("W5", "10", "402")))
    assert list(result["ALLOWED_MACHINES"]) == [(), ()]
    assert pd.isna(result.iloc[1]["MACHINE"])
 
 
def test_own_machines_replace_only_the_allowed_machines(monkeypatch):
    """Own machines replace ALLOWED_MACHINES; N_MACHINES and MACHINE stay calculated; invalid codes are ignored."""
    monkeypatch.setattr(module, "own_machines", own(("W2", "10", "2.2"), ("W2", "10", "9.9"), ("W1", "10", "9.9")))
    result = add_machine_info(steps(("W1", "10", "20"), ("W2", "10", "20")))
    allowed = by_work_order(result, "ALLOWED_MACHINES")
    assert allowed["W2"] == ("2.2",)                                      # own machine; 9.9 is not a machine of 20
    assert allowed["W1"] == ("2.1",)                                      # nothing valid left: calculated
    assert set(result["N_MACHINES"]) == {3} and set(result["MACHINE"]) == {"20_any"}
 
 
def test_own_machines_for_resources_without_machine_are_ignored(monkeypatch):
    """Steps on resources without machine or planned by time get no machine, even with an own value."""
    monkeypatch.setattr(module, "own_machines", own(("W4", "10", "2.1"), ("W5", "10", "4.1")))
    result = add_machine_info(steps(("W4", "10", "30"), ("W5", "10", "402")))
    assert list(result["ALLOWED_MACHINES"]) == [(), ()]
 
 
def test_own_file_with_missing_values_or_duplicates_raises(monkeypatch):
    """An empty key and the same step and machine twice are rejected."""
    monkeypatch.setattr(module, "own_machines", own(("W2", "10", None)))
    with pytest.raises(ValueError, match="must be filled"):
        module._own_machines()
 
    module.clear_machine_caches()
    monkeypatch.setattr(module, "own_machines", own(("W2", "10", "2.2"), ("W2", "10", "2.2")))
    with pytest.raises(ValueError, match="twice"):
        module._own_machines()
 
 
def test_table_saves_only_when_asked_and_shows_the_source(monkeypatch, tmp_path):
    """machines_table writes an Excel file only with save_to; SOURCE tells where the machines come from."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "open_steps", lambda day: pd.DataFrame(
        {"WORK_ORDER": ["W1", "W2"], "OPERATION_SEQ": [10, 10], "RESOURCE_ID": ["020", "020"]}))
    monkeypatch.setattr(module, "own_machines", own(("W2", "10", "2.2")))
 
    table = module.machines_table(DAY)
    assert list(table.columns) == module.TABLE_COLUMNS
    assert dict(zip(table["WORKORDER_BASE_ID"], table["SOURCE"])) == {"W1": "calculated", "W2": "own table"}
    assert list(tmp_path.iterdir()) == []
 
    target = tmp_path / "machines.xlsx"
    module.machines_table(DAY, save_to=target)
    assert len(pd.read_excel(target)) == 2