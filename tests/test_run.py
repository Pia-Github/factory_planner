import pandas as pd
import pytest
 
import cache
import run as module
from planner import RESULT_COLUMNS
 
DAY = "2026-11-02"
 
 
@pytest.fixture(autouse=True)
def pipeline(monkeypatch):
    """The steps of the pipeline replaced by fakes that record their calls; no setting in the environment."""
    monkeypatch.delenv("PLANNER_MAX_ROUNDS", raising=False)
    monkeypatch.delenv("PLANNER_WEEKS_IN_ADVANCE", raising=False)
    calls = {}
    table = pd.DataFrame({"WORKORDER_BASE_ID": ["A", "B"]})
 
    def build(day, use_file_as_is=False):
        calls["build"] = (day, use_file_as_is)
        return table
 
    def open_members(name):
        def fake(df, day, members=None, members_are_open=False):
            calls[name] = members_are_open
            return df
        return fake
 
    def plan(base, first_steps, date, **kwargs):
        calls["plan"] = kwargs
        kwargs["state"]["status"] = "completed"
        one = pd.DataFrame({"WORKORDER_BASE_ID": ["A"], "QTY_ADJUSTMENT": [1.6], "ITERATION": [1], "X": [0]})
        two = pd.DataFrame({"WORKORDER_BASE_ID": ["B"], "QTY_ADJUSTMENT": [float("nan")], "ITERATION": [2], "X": [0]})
        return {1: one, 2: two}, pd.DataFrame({"WORKORDER_BASE_ID": ["C"], "REASON": ["no machine"]})
 
    monkeypatch.setattr(module, "build_planning_table", build)
    monkeypatch.setattr(module, "add_material_info", lambda df, day: df)
    monkeypatch.setattr(module, "get_away_info", lambda df, day: df)
    monkeypatch.setattr(module, "add_prev_steps", open_members("prev"))
    monkeypatch.setattr(module, "add_block_info", open_members("block"))
    monkeypatch.setattr(module, "select_first_steps", lambda df, warn=True, rng=None: (df, df))
    monkeypatch.setattr(module, "plan_iterations", plan)
    return calls
 
 
def test_run_returns_the_result_table_the_steps_not_planned_and_the_state(pipeline):
    result, not_planned, state, plan_full, steps = module.run(DAY)
    assert list(result.columns) == RESULT_COLUMNS + module.MARK_COLUMNS
    assert list(result["WORKORDER_BASE_ID"]) == ["A", "B"]
    assert list(result["QTY_ADJUSTMENT"]) == [2, pd.NA]
    assert str(result["QTY_ADJUSTMENT"].dtype) == "Int64"
    assert list(not_planned["WORKORDER_BASE_ID"]) == ["C"]
    assert state["status"] == "completed"
    assert list(plan_full.columns) == ["WORKORDER_BASE_ID", "QTY_ADJUSTMENT", "ITERATION", "X"]
    assert list(steps["WORKORDER_BASE_ID"]) == ["A", "B"]
 
 
def test_run_uses_the_open_members_in_iteration_1_and_passes_the_settings_on(pipeline):
    module.run(DAY, max_rounds=7, weeks_in_advance=2, seed=5, use_file_as_is=True)
    assert pipeline["prev"] is True and pipeline["block"] is True
    assert pipeline["build"] == (pd.Timestamp(DAY), True)
    kwargs = pipeline["plan"]
    assert (kwargs["max_rounds"], kwargs["weeks_in_advance"], kwargs["seed"]) == (7, 2, 5)
    assert kwargs["resume"] is False and kwargs["fixed"] is None
 
 
def test_run_keeps_and_passes_on_the_given_state_for_resuming(pipeline):
    state = {"marker": 1}
    _, _, back, _, _ = module.run(DAY, state=state, resume=True)
    assert back is state
    assert pipeline["plan"]["state"] is state and pipeline["plan"]["resume"] is True
 
@pytest.mark.parametrize("name, value", [("PLANNER_MAX_ROUNDS", "abc"), ("PLANNER_MAX_ROUNDS", "1.5"),
                                         ("PLANNER_MAX_ROUNDS", "-1"), ("PLANNER_WEEKS_IN_ADVANCE", "x"),
                                         ("PLANNER_WEEKS_IN_ADVANCE", "-2")])
def test_wrong_settings_raise_a_clear_error(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        module._max_rounds() if name == "PLANNER_MAX_ROUNDS" else module._weeks_in_advance()
 
 
def test_result_table_of_no_iterations_is_empty_with_all_columns():
    result = module.result_table(module.full_plan_table({}))
    assert result.empty and list(result.columns) == RESULT_COLUMNS + module.MARK_COLUMNS
 
 
def test_run_command_runs_and_saves_the_result_for_validation_and_export(pipeline, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLANNER_MAX_ROUNDS", "9")
    path = tmp_path / "last_run.pkl"
    output = module.run_command(DAY, seed=2, cache_path=path)
    assert len(output) == 5
    cached = cache.load_run(path)
    assert cached["day"] == pd.Timestamp(DAY) and cached["status"]["status"] == "completed"
    assert cached["settings"] == {"seed": 2, "use_file_as_is": False, "max_rounds": 9, "weeks_in_advance": None}
    assert list(cached["result_df"]["WORKORDER_BASE_ID"]) == ["A", "B"]
    assert "make validation or make export" in capsys.readouterr().out
 
 
def test_run_prints_the_seconds_of_every_step(pipeline, capsys):
    module.run(DAY)
    line = [row for row in capsys.readouterr().out.splitlines() if row.startswith("seconds:")][0]
    for name in ["planning table", "material", "away / waiting", "earlier steps", "blocks", "first steps", "planner"]:
        assert name in line