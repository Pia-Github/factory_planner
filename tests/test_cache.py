import pandas as pd
import pytest
 
import cache
 
 
def save(path, **changes):
    args = dict(day="2026-11-02", result_df=pd.DataFrame({"A": [1]}), not_planned=pd.DataFrame(),
                state={"status": "aborted", "error": "boom", "iterations": {1: "big"}},
                plan_full_df=pd.DataFrame({"M": [("2.1", "2.2")]}), steps_df=pd.DataFrame(), settings={"seed": 0})
    args.update(changes)
    return cache.save_run(path=path, **args)
 
 
def test_a_saved_run_comes_back_unchanged_without_the_big_state(tmp_path):
    path = tmp_path / "sub" / "last_run.pkl"
    assert save(path) == path
    cached = cache.load_run(path)
    assert cached["day"] == pd.Timestamp("2026-11-02") and cached["settings"] == {"seed": 0}
    assert cached["status"] == {"status": "aborted", "error": "boom"}
    assert cached["plan_full_df"].loc[0, "M"] == ("2.1", "2.2")                 # tuples stay tuples
    assert "run at" in cache.describe_run(cached) and "status: aborted" in cache.describe_run(cached)
 
 
def test_a_second_run_replaces_the_file(tmp_path):
    path = tmp_path / "last_run.pkl"
    save(path)
    save(path, day="2026-11-09")
    assert cache.load_run(path)["day"] == pd.Timestamp("2026-11-09")
 
 
def test_no_file_and_an_unreadable_file_say_to_run_again(tmp_path):
    with pytest.raises(FileNotFoundError, match="make run"):
        cache.load_run(tmp_path / "missing.pkl")
    broken = tmp_path / "broken.pkl"
    broken.write_bytes(b"not a pickle")
    with pytest.raises(ValueError, match="make run"):
        cache.load_run(broken)