"""Load the raw Excel tables once; all other modules import them from here."""
import os
import time
from pathlib import Path
 
import pandas as pd
from dotenv import load_dotenv
from loguru import logger
from tqdm import tqdm
 
# Load the settings from the file ".env" in the repository (if it exists). Real environment variables win.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
 
# Folder with the Excel files. Default: the anonymized examples in the repository.
# For real data set the environment variable PLANNER_DATA_DIR (or change the path here).
DATA_DIR = Path(os.environ.get(
    "PLANNER_DATA_DIR",
    Path(__file__).resolve().parent.parent / "example_data",
))
 
# Excel reader for the nine big tables: "calamine" (package python-calamine) reads them about 8 times faster than
# pandas' default "openpyxl" and gives exactly the same tables. The small optional files below keep the default.
READ_ENGINE = "calamine"
 
# variable name -> (file name, extra arguments for pd.read_excel)
_FILES = {
    "df_1_order_to_work_order": ("1_order_to_work_order.xlsx", {}),
    "df_2_work_order_to_operation": ("2_work_order_to_operation.xlsx", {}),
    "df_4_z_planning_resource": ("4_z_planning_resource.xlsx",
                                 {"dtype": {"RESOURCE_ID": str, "MACHINE_CODE": str}}),
    "df_5_z_machine": ("5_z_machine.xlsx", {"dtype": {"MACHINE_CODE": str}}),
    "df_6_z_machine_weekly_hours": ("6_z_machine_weekly_hours.xlsx", {}),
    "df_7_company_closure": ("7_company_closure.xlsx", {}),
    "df_8_machine_traceability": ("8_machine_traceability.xlsx", {}),
    "df_10_labor_ticket": ("10_labor_ticket.xlsx", {}),
    "df_11_material_requirement": ("11_material_requirement.xlsx", {}),
}
 
# Optional files in the same folder: variable name -> (file name, extra arguments for pd.read_excel).
# If a file does not exist, the variable is None and the values are calculated.
#   capacities.xlsx  own capacities and waiting times (several sheets, see capacities.py)
#   open_steps.xlsx  own table of open steps (see open_steps.py)
#   waiting_status.xlsx  own values for away / waiting work orders per day (see waiting_status.py)
#   machines.xlsx    own machines a step may run on (see machines.py)
#   planning_table.xlsx  own values for the planning table, complete or with gaps (see planning_table.py)
#   planned_steps.xlsx   steps the human planner has planned already, kept fixed by the planner (see planner.py)
_OPTIONAL_FILES = {
    "own_capacities": ("capacities.xlsx",
                       {"sheet_name": None,
                        "dtype": {"MACHINE_CODE": str, "RESOURCE_ID": str, "OPERATION_TYPE": str}}),
    "own_open_steps": ("open_steps.xlsx", {}),
    "own_waiting_status": ("waiting_status.xlsx", {"dtype": {"WORKORDER_BASE_ID": str, "SEQUENCE_NO": str}}),
    "own_machines": ("machines.xlsx",
                     {"dtype": {"WORKORDER_BASE_ID": str, "SEQUENCE_NO": str, "MACHINE_CODE": str}}),
    "own_planning_table": ("planning_table.xlsx",
                           {"dtype": {"WORKORDER_BASE_ID": str, "SEQUENCE_NO": str, "RESOURCE": str,
                                      "MACHINE": str, "ALLOWED_MACHINES": str, "START_MACHINE": str}}),
    "own_planned_steps": ("planned_steps.xlsx", {"dtype": {"WORKORDER_BASE_ID": str, "SEQUENCE_NO": str}}),
}
 
 
def load_tables(data_dir=DATA_DIR):
    """
    Reads all Excel files of _FILES from data_dir (with READ_ENGINE) and shows a progress bar with the file that is
    loading.
 
    Returns:
        dict {variable name: DataFrame}.
    """
    tables, stats = {}, []
    start = time.time()
    with tqdm(total=len(_FILES), unit="file") as bar:
        for name, (file, kwargs) in _FILES.items():
            bar.set_description(f"Loading {file:<34}")
            path = Path(data_dir) / file
            t0 = time.time()
            try:
                tables[name] = pd.read_excel(path, engine=READ_ENGINE, **kwargs)
            except FileNotFoundError:
                bar.close()
                logger.error(f"File not found: {path}. Check DATA_DIR or the environment variable "
                             f"PLANNER_DATA_DIR.")
                raise
            stats.append((file, len(tables[name]), time.time() - t0))
            bar.update(1)
 
    for file, rows, seconds in stats:                    # logged after the bar, so the output stays clean
        logger.info(f"{file}: {rows} rows ({seconds:.1f} s)")
    logger.success(f"All {len(tables)} tables loaded from {data_dir} in {time.time() - start:.1f} s")
    return tables
 
 
def load_optional_files(data_dir=DATA_DIR):
    """
    Reads the optional files of _OPTIONAL_FILES from data_dir. A file that does not exist is not an error.
 
    Returns:
        dict {variable name: content}. The content is None if the file does not exist; for capacities.xlsx
        it is a dict {sheet name: DataFrame}, for the other files a DataFrame.
    """
    found = {}
    for name, (file, kwargs) in _OPTIONAL_FILES.items():
        path = Path(data_dir) / file
        if path.exists():
            found[name] = pd.read_excel(path, **kwargs)
            logger.info(f"{file}: found, will be used")
        else:
            found[name] = None
            logger.info(f"{file}: not found (optional), values are calculated")
    return found
 
 
_tables = load_tables()
_optional = load_optional_files()
 
df_1_order_to_work_order = _tables["df_1_order_to_work_order"]
df_2_work_order_to_operation = _tables["df_2_work_order_to_operation"]
df_4_z_planning_resource = _tables["df_4_z_planning_resource"]
df_5_z_machine = _tables["df_5_z_machine"]
df_6_z_machine_weekly_hours = _tables["df_6_z_machine_weekly_hours"]
df_7_company_closure = _tables["df_7_company_closure"]
df_8_machine_traceability = _tables["df_8_machine_traceability"]
df_10_labor_ticket = _tables["df_10_labor_ticket"]
df_11_material_requirement = _tables["df_11_material_requirement"]
 
# Optional own values (None = file does not exist).
own_capacities = _optional["own_capacities"]
own_open_steps = _optional["own_open_steps"]
own_waiting_status = _optional["own_waiting_status"]
own_machines = _optional["own_machines"]
own_planning_table = _optional["own_planning_table"]
own_planned_steps = _optional["own_planned_steps"]