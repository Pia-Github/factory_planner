"""Shared test setup: point data.py to tiny tables, so that importing it takes no time."""
import os
import tempfile
from pathlib import Path

import pandas as pd

# Same file names as data.py expects. The ID columns are numbers on purpose (as in Excel),
# so the test can check that data.py turns them into text.
_TINY_TABLES = {
    "1_order_to_work_order.xlsx": {"WORK_ORDER": ["A", "B"]},
    "2_work_order_to_operation.xlsx": {"WORK_ORDER": ["A", "B"]},
    "4_z_planning_resource.xlsx": {"RESOURCE_ID": [402, 705], "MACHINE_CODE": [1.04, 3.144]},
    "5_z_machine.xlsx": {"MACHINE_CODE": [1.04, 3.144]},
    "6_z_machine_weekly_hours.xlsx": {"WEEK": [1, 2]},
    "7_company_closure.xlsx": {"START_DATE": ["2026-12-24", "2026-12-25"]},
    "8_machine_traceability.xlsx": {"MACHINE_CODE": [1.04, 3.144]},
    "10_labor_ticket.xlsx": {"WORK_ORDER": ["A", "B"]},
    "11_material_requirement.xlsx": {"WORK_ORDER": ["A", "B"]},
}

# This runs before any test module is imported, so `import data` reads the tiny tables.
_data_dir = Path(tempfile.mkdtemp(prefix="planner_test_data_"))
for file_name, columns in _TINY_TABLES.items():
    pd.DataFrame(columns).to_excel(_data_dir / file_name, index=False)
os.environ["PLANNER_DATA_DIR"] = str(_data_dir)