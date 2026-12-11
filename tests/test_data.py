import pandas as pd
import pytest
import data


TABLES = [
    "df_1_order_to_work_order", "df_2_work_order_to_operation", "df_4_z_planning_resource",
    "df_5_z_machine", "df_6_z_machine_weekly_hours", "df_7_company_closure",
    "df_8_machine_traceability", "df_10_labor_ticket", "df_11_material_requirement",
]


def test_all_tables_are_loaded():
    not_loaded = [name for name in TABLES
                  if not isinstance(getattr(data, name, None), pd.DataFrame)
                  or getattr(data, name).empty]
    assert not not_loaded, f"tables missing or empty: {not_loaded}"


def test_id_columns_are_text():
    for table, column in [(data.df_4_z_planning_resource, "RESOURCE_ID"),
                          (data.df_4_z_planning_resource, "MACHINE_CODE"),
                          (data.df_5_z_machine, "MACHINE_CODE")]:
        assert table[column].map(type).eq(str).all(), f"{column} is not text"


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        data.load_tables(tmp_path)  # empty folder