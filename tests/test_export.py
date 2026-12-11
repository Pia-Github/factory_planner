import pandas as pd
import pytest
 
import cache
import export as module
 
DAY = "2026-11-02"
 
 
@pytest.fixture
def result_df():
    return pd.DataFrame({"WORKORDER_BASE_ID": ["A", "B"], "QTY_ADJUSTMENT": pd.array([2, None], dtype="Int64")})
 
 
def test_export_plan_saves_the_sheet_plan_under_the_default_name_and_overwrites(result_df, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert module.export_plan(result_df, DAY) == "suggested_plan_2026-11-02.xlsx"
    module.export_plan(result_df.iloc[[0]], DAY)                                # second run of the day: overwritten
    sheets = pd.read_excel("suggested_plan_2026-11-02.xlsx", sheet_name=None)
    assert list(sheets) == ["plan"] and list(sheets["plan"]["WORKORDER_BASE_ID"]) == ["A"]
    assert "WARNING" not in capsys.readouterr().out
 
 
def test_export_plan_saves_to_the_given_path_and_warns_if_the_run_is_not_complete(result_df, tmp_path, capsys):
    file = tmp_path / "mine.xlsx"
    module.export_plan(result_df, DAY, save_to=str(file), state={"status": "aborted"})
    assert file.exists() and "WARNING" in capsys.readouterr().out
    module.export_plan(result_df, DAY, save_to=str(file), state={"status": "completed"})
    assert "WARNING" not in capsys.readouterr().out
 
 
def test_export_uses_the_saved_run_and_the_day_of_the_plan(result_df, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "last_run.pkl"
    cache.save_run("2026-11-09", result_df, pd.DataFrame(), {"status": "max_rounds"}, pd.DataFrame(), pd.DataFrame(),
                   path=path)
    assert module.export(cache_path=path) == "suggested_plan_2026-11-09.xlsx"
    out = capsys.readouterr().out
    assert "plan of 2026-11-09" in out and "WARNING" in out
    assert list(pd.read_excel("suggested_plan_2026-11-09.xlsx")["WORKORDER_BASE_ID"]) == ["A", "B"]
 
 
def test_export_without_a_saved_run_says_to_run_first(tmp_path):
    with pytest.raises(FileNotFoundError, match="make run"):
        module.export(cache_path=tmp_path / "missing.pkl")