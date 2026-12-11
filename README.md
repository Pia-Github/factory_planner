# factory_planner

Rule-based weekly production planner: for every open work-order step it suggests a machine, an ISO week and
a position in the machine's list, as an Excel plan that planners can use as a starting point.

> **Status:** the whole chain is in place and tested: loading the data, the open steps of a day, capacities, waiting products, earlier steps, machines and material, the planning table, the first steps, the iterative planner, the check of the plan and the Excel export.

## Setup

The project uses [uv](https://docs.astral.sh/uv/).

```bash
uv sync                      # creates .venv and installs the packages from pyproject.toml / uv.lock
cp .env.example .env         # optional: your own settings (see "Settings")
```

## Quick start: plan a day

```bash
make run                          # plan day 2026-11-02 and keep the result
make validation                   # optional: check the plan (uses the result of make run, no new run)
make export                       # save suggested_plan_2026-11-02.xlsx (uses the result of make run, no new run)
make run DAY=2026-11-09           # another day
```

`make run` is the command of the human planner. It loads the tables (about 20 seconds), builds the planning table
and plans all steps in iterations. The result is saved in `.cache/last_run.pkl`. After that the planner decides:
`make validation` checks the plan (one line with the rule violations), `make export` writes the Excel file with the
sheet `plan` into the current folder. Both read the saved result and are finished in seconds. Own values can be given
before the run, in optional files in the data folder (see "Optional own files").

## Project structure

```
factory_planner/
├── src/
│   ├── data.py            # loads the nine Excel tables and the optional own files (progress bar, log)
│   ├── open_steps.py      # which steps are still open on day x (also usable as a command)
│   ├── capacities.py      # capacities and waiting times per week (also usable as a command)
│   ├── waiting_status.py  # which work orders are away or waiting on day x (also usable as a command)
│   ├── previous_steps.py  # is an earlier step still open? (also usable as a command)
│   ├── machines.py        # which machines can a step use? (also usable as a command)
│   ├── material.py        # which steps wait for material or a semi-finished part? (also usable as a command)
│   ├── step_timing.py     # splitting steps over weeks, date after a step (no command)
│   ├── progress.py        # booked and remaining hours of a step (also usable as a command)
│   ├── planning_table.py  # the planning table: one row per open step (also usable as a command)
│   ├── first_steps.py     # which steps are planned first on each resource? (also usable as a command)
│   ├── planner.py         # the iterative planner (no command, used by run.py)
│   ├── run.py             # the whole run: table, first steps, planner, result (also usable as a command)
│   ├── cache.py           # saves the result of make run for validation and export (no command)
│   ├── validation.py      # key figures and rules for the saved plan (also usable as a command)
│   └── export.py          # saves the saved plan as Excel file (also usable as a command)
├── tests/
│   ├── conftest.py        # tiny test tables, so that the tests never load the real data
│   ├── test_data.py
│   ├── test_open_steps.py
│   ├── test_capacities.py
│   ├── test_waiting_status.py
│   ├── test_previous_steps.py
│   ├── test_machines.py
│   ├── test_material.py
│   ├── test_step_timing.py
│   ├── test_progress.py
│   ├── test_planning_table.py
│   ├── test_first_steps.py
│   ├── test_planner.py
│   ├── test_run.py
│   ├── test_cache.py
│   ├── test_validation.py
│   └── test_export.py
├── example_data/          # anonymized example tables (see "Data")
├── .env.example           # template of all settings (the real ".env" stays on your computer)
├── Makefile               # shortcuts: make run (the plan), validation, export, test and one command per table
├── pyproject.toml
└── uv.lock
```

Created by the programs and ignored by git: `.cache/last_run.pkl` (the saved result of `make run`) and the Excel files
that `make export` or `--save-to` write. `.cache/` must be in `.gitignore`.

## Data

The planner reads nine Excel tables (one file per database query):

| File | Content |
|---|---|
| `1_order_to_work_order.xlsx` | one row per work order |
| `2_work_order_to_operation.xlsx` | one row per step of a work order |
| `4_z_planning_resource.xlsx` | planning resources and their machines |
| `5_z_machine.xlsx` | machines |
| `6_z_machine_weekly_hours.xlsx` | weekly hours per machine |
| `7_company_closure.xlsx` | company closure days |
| `8_machine_traceability.xlsx` | machines the parts ran on |
| `10_labor_ticket.xlsx` | one row per labour ticket (booked hours) |
| `11_material_requirement.xlsx` | material requirements |

**`example_data/` is anonymized.** Loading the nine tables takes about 15 to 20 seconds.

To use other data, point the setting `PLANNER_DATA_DIR` to a folder with files of the same names (in `.env`, or
as an environment variable):

```bash
export PLANNER_DATA_DIR="/path/to/your/data"
```

Real data must never be committed (the `.gitignore` excludes `*.xlsx` and `data/`; only `example_data/` is allowed).

Loading the tables takes a while for big files. `data.py` reads the nine tables with the fast Excel reader `calamine`
(package `python-calamine`, installed by `uv sync`; about eight times faster than pandas' default reader, the tables are
exactly the same), shows a progress bar with the file that is loading and logs the number of rows per file at the end.
The tables are loaded once per Python process. The small optional files are read with the default reader.

### Optional own files

More files can be put into the same folder. All are optional: if a file does not exist, nothing is wrong and
the values are calculated. `data.py` logs for each of them whether it was found.

| File | Content | Used by |
|---|---|---|
| `capacities.xlsx` | own capacities and waiting times (several sheets, see "Capacities") | `capacities.py` |
| `open_steps.xlsx` | own table of open steps | `open_steps.py` |
| `waiting_status.xlsx` | own waiting and away information per step and day | `waiting_status.py` |
| `machines.xlsx` | own allowed machines per step | `machines.py` |
| `planning_table.xlsx` | own values of the planning table, or a complete planning table | `planning_table.py` |
| `planned_steps.xlsx` | steps that the human planner has planned already (fixed steps) | `planner.py` |

## Settings

The assumptions of the calculation can be changed without touching the code. Copy `.env.example` to `.env`
(git ignores `.env`), remove the `#` in front of a setting and enter your value. A real environment variable
beats `.env`; without a setting the default in the code is used. A change takes effect when a program starts
again (in a notebook: restart the kernel).

| Setting | Meaning | Default |
|---|---|---|
| `PLANNER_DATA_DIR` | folder with the Excel files | `example_data` |
| `PLANNER_RESOURCE_QUANTILE` | quantile of the weekly hours of resources without machine data | 0.80 |
| `PLANNER_MACHINE_QUANTILE` | quantile of the planned hours of past weeks of a machine | 0.50 (median) |
| `PLANNER_CLOSURE_QUANTILE` | quantile for the closure-day factor of machines | 0.50 (median) |
| `PLANNER_SUBCONTRACT_QUANTILE` | quantile of the real duration of subcontracted steps | 0.75 |
| `PLANNER_WAITING_QUANTILE` | quantile of the waiting time on resources planned by time | 0.75 |
| `PLANNER_SUBCONTRACT_DAYS` | every subcontracted step takes this many days, nothing is measured | not set |
| `PLANNER_CAPACITY_WEEKS` | number of weeks in the capacity table | 12 |
| `PLANNER_SHORTEST_FIRST` | `true`: of two work orders the one with the shorter remaining duration goes first; `false`: the longer one | `true` |
| `PLANNER_HOURS_PER_DAY` | hours that one day of a subcontracted or waiting step counts for in that remaining duration | 8 |
| `PLANNER_MAX_ROUNDS` | safety limit for the number of rounds (iterations) of one run, whole number | 1500 |
| `PLANNER_WEEKS_IN_ADVANCE` | planning horizon in weeks (a machine stops planning after day x plus that many weeks) | not set (no horizon) |

Quantiles are numbers between 0 and 1 (0.8 = 80th percentile). In Python a function argument beats the setting.
Wrong values (text, negative numbers ...) raise an error with the name of the setting before the tables are loaded.

## Open steps

`open_steps(day)` returns every step that is still open on day x, with its remaining hours.

1. The work order exists on day x (`WO_CREATE_DATE <= day`).
2. The step is not closed on day x (`OPERATION_CLOSE_DATE` is empty or after day x).
3. From the data stand on, work order and step must have status `R` or `F`. For earlier days this rule is
   skipped, because the status describes the data stand and would wrongly remove steps that were open then.

The result has the columns of the master table plus `IS_EXTERNAL`, `PLANNED_H`, `BOOKED_PERSON_H`,
`BOOKED_MACHINE_H`, `BOOKED_H`, `IS_OPEN` and `REMAINING_H` (planned minus booked hours, never below 0).

Nothing is displayed or saved unless you ask for it. If the file `open_steps.xlsx` exists in the data folder, this
table is used as it is (no rules applied) instead of building one. It needs the same columns as the table that
`open_steps` creates; missing columns raise an error. A table saved with `--save-to` has this format.

### Command line

```bash
make open_steps                                          # summary only
make open_steps ARGS="--show"                            # print the table
make open_steps ARGS="--save-to open_steps.xlsx"         # save it as Excel
make open_steps DAY=2026-11-09 ARGS="--show"             # another day (default in the Makefile: 2026-11-02)
```

### Python

From inside `src/`:

```python
from open_steps import open_steps

steps = open_steps("2026-11-02")                                   # nothing shown or saved
steps = open_steps("2026-11-02", show=True, save_to="open_steps.xlsx")
```

## Capacities

`capacities.py` answers: how many hours can a resource or machine deliver in an ISO week, and how many days does
a step wait or stay away?

| Value | Where it comes from |
|---|---|
| Machine, hours of a week | planned hours of the week (table 6); without them: quantile of the planned hours of past weeks without closure days, at most the machine's maximum, times a measured closure factor |
| Resource without machine data, hours of a week | quantile of the hours it finished per week in the last months, times the open share of the week |
| Subcontracted step, days | quantile of the real duration of closed subcontracted steps (or a fixed number of days, see `PLANNER_SUBCONTRACT_DAYS`) |
| Resource planned by time, waiting days | quantile of the real days between the step before and the step |

Every value is calculated with the data known before the week, so past weeks can be used to check the plan.
The assumptions (quantiles, fixed days, number of weeks) are the settings above.

### Own values

If `capacities.xlsx` exists in the data folder, its values are used and everything it does not name is
calculated. All, some or no values can be given. The file has up to four sheets; sheets and rows can be left out.
A row with an empty key or an empty value counts as "not given".

| Sheet | Columns | Meaning |
|---|---|---|
| `machines` | `MACHINE_CODE`, `YEAR`, `WEEK`, `CAPACITY_H` | hours of a machine in a week |
| `resources` | `RESOURCE_ID`, `YEAR`, `WEEK`, `CAPACITY_H` | hours of a resource without machine data in a week |
| `subcontract` | `OPERATION_TYPE`, `YEAR`, `WEEK`, `DURATION_DAYS` | days a subcontracted step takes |
| `waiting` | `RESOURCE_ID`, `YEAR`, `WEEK`, `TIME_DAYS` | days a step waits on a resource planned by time |

- An own capacity is final: closure days do not reduce it, and it replaces the planned hours of table 6.
- `YEAR` and `WEEK` empty: the row applies to every week. A row for a week beats it. Only one of the two filled
  raises an error, and so does the same key (and week) twice.
- Machine codes and IDs should be text in Excel (`3.10`, not the number 3.1).
- Rows that cannot be used (a machine or resource that is not planned by capacity) are ignored with a warning.

### Command line

```bash
make capacities                                          # summary only
make capacities ARGS="--show"                            # print the tables
make capacities ARGS="--save-to capacities_check.xlsx"   # save them as Excel (one sheet per table)
make capacities DAY=2026-11-09                           # another first week (default: 2026-11-02)
```

The tables have one row per machine, resource or type and week, for `PLANNER_CAPACITY_WEEKS` weeks starting
with the week of `DAY`. The column `SOURCE` says where each value comes from (own table, planned hours,
calculated ...). A saved file has the format of `capacities.xlsx` plus the column `SOURCE`. To use it as own
values, keep only the rows you want to fix: every row of the file counts as an own value.

### Python

From inside `src/`:

```python
from capacities import capacity_table, get_planning_info

tables = capacity_table("2026-11-02", weeks=4, show=True)       # dict of four tables
info = get_planning_info("12345", 20, "2026-11-02")              # capacities of one step in that week
```

## Waiting status

`waiting_status.py` answers: which work orders are away (subcontracted) or waiting (resource planned by time) on
day x, and when is the product back? The flags are per work order: a work order is away if the step before the
step is closed but the subcontracted step is not finished yet. The typical durations come from `capacities.py`.

`waiting_status_table(day)` returns the open steps of the day with `IS_AWAY`, `IS_WAITING`, `EXT_TIME`,
`WAIT_TIME`, `AGAIN_AVAIL_EXT`, `AGAIN_AVAIL_WAIT` and `SOURCE` (own file or calculated).

**Own values:** if `waiting_status.xlsx` exists, its values are used and everything it does not name is calculated.

| Column | Meaning |
|---|---|
| `WORKORDER_BASE_ID`, `SEQUENCE_NO`, `DATE` | the step and the day; `DATE` is required in every row |
| `IS_AWAY`, `IS_WAITING` | `TRUE` or `FALSE` |
| `AGAIN_AVAIL_EXT`, `AGAIN_AVAIL_WAIT` | date the product is back |

Every value column counts on its own: filled = used, empty = calculated. A value is valid for the whole work
order on that day. Rows of work orders that are not in the table are ignored with a warning; missing columns,
a missing `DATE`, the same step and day twice or conflicting values raise an error.

```bash
make waiting_status                                      # summary only
make waiting_status ARGS="--show"                        # print the table
make waiting_status ARGS="--save-to waiting_status.xlsx" # save it as Excel (to adjust single rows)
```

## Previous steps

`previous_steps.py` answers: is an earlier step of the same work order still open on day x? A step can only start
when the steps before it are finished.

`previous_steps_table(day)` returns the open steps of the day with the column `PREV_STEPS` (`True` = an earlier
step is still open, `False` = the step can start, `<NA>` = step not in the master table).

Only "member" steps count as earlier steps. In the table the members are the open steps of the day, so a change in
`open_steps.xlsx` changes the result. The iterative planner uses the remaining steps plus the steps planned so far,
and their simulated close date decides whether they are still open; the human planner cannot change this.
There is no own file.

```bash
make previous_steps ARGS="--show"
```

## Machines

`machines.py` answers: which machine can a step run on? The result has `N_MACHINES`, `MACHINE` (the machine of a
resource with one machine, otherwise a placeholder) and `ALLOWED_MACHINES` (the machines the part has run on before,
from table 8, limited to the active machines of the resource). Resources planned by time or without machines get no
machine.

`machines_table(day)` returns the open steps of the day with these columns and `SOURCE`.

**Own values:** if `machines.xlsx` exists, it replaces `ALLOWED_MACHINES` for the steps it names. One row per allowed
machine, columns `WORKORDER_BASE_ID`, `SEQUENCE_NO`, `MACHINE_CODE` (text in Excel, e.g. `3.10`). Machines that are
not active machines of the step's resource are ignored with a warning; missing columns, empty keys or the same step
and machine twice raise an error.

```bash
make machines ARGS="--show"
make machines ARGS="--save-to machines.xlsx"
```

## Material

`material.py` answers: which steps must wait for material or for a semi-finished part? Material not yet issued means
the step starts next week at the earliest; a semi-finished work order must be finished before the step that
consumes it. The rules can be switched off with the constants `USE_MATERIAL_RULE` and `USE_SEMI_RULE` at the top of
the file.

`material_table(day)` returns the open steps of the day with the material information (`MATERIAL_NOT_BEFORE`,
`IS_MATERIAL_BLOCKED`, `AGAIN_AVAIL_MATERIAL`, `SEMI_PRODUCERS`, `IS_SEMI_BLOCKED`, `AGAIN_AVAIL_SEMI` ...).
There is no own file: to change the result, change `11_material_requirement.xlsx`.

```bash
make material ARGS="--show"
```

## Step timing

`step_timing.py` has two functions for the planner and no command line:

- `split_steps(df)` splits a step that does not fit into the rest of the week into pieces over the following weeks
  (one row per piece with `TOTAL_HRS`, `PIECE_QTY`, `QTY_ADJUSTMENT`, `SPLIT_PART`). The pieces start on Monday; a
  step is not split if the capacity is unknown.
- `add_date_after(df)` adds `DATE_AFTER`, the date on which the resource is free again: the weekly capacity is spread
  over five working days, weekends are skipped, company closures are not considered.

## Progress

`progress.py` answers: how much work has been done on a step already? From the labour tickets it gives the booked
setup and run hours, the machine the step started on and the hours that are left.

`progress_table(day)` returns the open steps of the day with `BOOKED_SETUP_H`, `BOOKED_RUN_H`, `START_MACHINE`,
`REMAINING_SETUP_H` and `REMAINING_RUN_H`. There is no own file and there are no settings: to change the result,
change `10_labor_ticket.xlsx`.

```bash
make progress ARGS="--show"
```

## Planning table

`planning_table.py` builds the table the planner works on: one row per open step of day x with resource, machines,
due date, planned and remaining hours, quantities, capacity of the week, the planning date and the marks "not to
plan" (`NOT_TO_PLAN`, `NOT_TO_PLAN_REASON`: resources that are not planned, steps without hours).

`planning_table(day)` returns it with the column `SOURCE` (own file or calculated).

**Own values (`planning_table.xlsx`)** can be used in two ways:

- **Variant 2 (default): own values over the calculated table.** The file can have only some rows and gaps. Required
  columns are `WORKORDER_BASE_ID` and `SEQUENCE_NO`, all others are optional. Every value counts on its own:
  filled = used, empty = calculated. A value replaces only its own column; columns that depend on it are not
  calculated again (give `RESOURCE_ROWID`, `N_MACHINES` and `CAPACITY_H` as well if you change `RESOURCE`, and
  `TOTAL_HRS` if you change `SETUP_HRS` or `RUN_HRS`). Plan positions and machines are not read from this file
  (use `planned_steps.xlsx` and `machines.xlsx`); such columns are ignored with a warning. Rows of steps that are not
  open are ignored with a warning, rows that are not in the file are calculated.
- **Variant 1: the file as it is (`--use-file-as-is`).** The file is a complete planning table and the starting point
  of the plan. Nothing is calculated, added, left out or checked; only the data types are converted and the columns
  the planner needs must be there, otherwise there is an error with their names. `ALLOWED_MACHINES` is text with
  commas (`2.1, 2.2`). Without the file there is an error.

A table saved with `--save-to` has this format. To use it as own values, keep only the rows and values you want to
fix, because every filled value counts as an own value.

```bash
make planning_table ARGS="--show"
make planning_table ARGS="--save-to planning_table.xlsx"
make planning_table ARGS="--use-file-as-is --show"        # variant 1
```

## First steps

`first_steps.py` answers: which steps are planned first on each resource? These are the steps that can start now (not
away, not waiting, no earlier step open, no material or semi-finished block), ranked, and reduced to as many steps as
the resource has machines. Started steps come first, then the earliest due date; for equal due dates the remaining
duration of the work order decides (`PLANNER_SHORTEST_FIRST`, `PLANNER_HOURS_PER_DAY`). Equal steps are chosen
randomly with a start value (`--seed`, default 0), so a run can be repeated.

`first_steps_table(day)` returns the steps of iteration 1: the chosen step per resource and machine. As in
`previous_steps`, all steps of the planning table count as open, so changes in `open_steps.xlsx` take effect.

```bash
make first_steps ARGS="--show"
make first_steps ARGS="--seed 1"
```

## Planner

`planner.py` plans all open steps in iterations; it has no command line, `run.py` calls it. Each iteration puts the
first steps of every resource on a machine, the plan is simulated (the planned steps get a simulated close date),
and the next iteration starts from there. The planner assigns machines (only allowed machines, earliest due date
first), uses the weekly hours of every machine, splits steps that do not fit into the week and respects the
material and semi-finished rules. The loop ends when no step remains, `max_rounds` is reached, every resource has
reached the planning horizon or nothing can be planned any more.

If a run fails or is interrupted, the iterations up to the last complete round are kept.

**Fixed steps (`planned_steps.xlsx`):** steps that the human planner has planned already are not planned again. They
come back unchanged as iteration 0 and occupy their machine; everything else is planned behind them. The file needs
the ten columns of the result (`ROWID`, `WEEK_NUMBER`, `WEEK_YEAR`, `WORKORDER_BASE_ID`, `SEQUENCE_NO`, `ORDER_NO`,
`ORDER_NO_DAY`, `QTY_ADJUSTMENT`, `ADJUSTMENT`, `RESOURCE_ROWID`). Seven are used and must be filled in every row:
`WORKORDER_BASE_ID`, `SEQUENCE_NO`, `WEEK_YEAR`, `WEEK_NUMBER`, `ORDER_NO`, `RESOURCE_ROWID` (`ROWID` of the machine row)
and `QTY_ADJUSTMENT` (may be empty = 0). Other columns may be in the file (e.g. when a complete result is given back)
but are ignored. A complete result of `make export` can therefore be changed and used as `planned_steps.xlsx`.

## Run

`run.py` is the whole run: planning table (with the own files), material information, away and waiting flags,
earlier steps, blocks, first steps and the planner. All steps count as open in iteration 1, so changes in
`open_steps.xlsx` take effect.

```bash
make run                                   # one line: iterations, rows, steps not planned, status
make run ARGS="--show"                     # also print the result and the steps not planned
make run ARGS="--seed 1"                   # another random choice between equal steps
make run ARGS="--use-file-as-is"           # planning_table.xlsx as it is (variant 1)
```

**The result is saved.** At the end of `make run` the result is saved in `.cache/last_run.pkl` (`cache.py`; the folder
`.cache/` must be in `.gitignore`). Every run replaces the file. `make validation` and `make export` read it and do not
plan again. The file holds the plan, the steps not planned, the planning table, the day, the time of the run and its
status (not the full state for resuming). It is a pickle and only readable with the same pandas version; if it cannot
be read, run `make run` again. The file is not checked against the data: if you change an Excel file or a setting
after the run, the plan is out of date and `make run` has to be repeated. `validation` and `export` print the day and
the time of the plan they use. `run(day)` in Python does not save anything.

On the example data one round takes about one second, so a run with 50 rounds takes about a minute after the tables
are loaded.

The settings of a run are `PLANNER_MAX_ROUNDS` and `PLANNER_WEEKS_IN_ADVANCE` (see "Settings"). In the status line
`completed` means all steps are planned. `max_rounds` or `aborted` means the plan stops at the last complete round:
raise `PLANNER_MAX_ROUNDS` or look at the error.

In Python `run(day)` returns five values:

```python
from run import run

result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02")
```

| Value | Content |
|---|---|
| `result_df` | the plan: one row per piece of a step, columns `ROWID`, `WEEK_NUMBER`, `WEEK_YEAR`, `WORKORDER_BASE_ID`, `SEQUENCE_NO`, `ORDER_NO`, `ORDER_NO_DAY`, `QTY_ADJUSTMENT`, `ADJUSTMENT`, `RESOURCE_ROWID`, `NOT_TO_PLAN`, `NOT_TO_PLAN_REASON` |
| `not_planned` | steps that could not be planned, with the reason |
| `state` | `state["status"]` is `completed`, `max_rounds` or `aborted`; `state["error"]` the error of an aborted run |
| `plan_full_df` | the same rows as `result_df` with all columns of the planner (for `validation.py`) |
| `steps_df` | the planning table the run started from (for `validation.py`) |

**Continue a run (Python / notebook only):** the state stays in memory and is lost when the kernel restarts or the
script ends.

```python
state = {}
result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02", state=state)
# state["status"] is "max_rounds" or "aborted": do not run the lines above again, but:
result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02", state=state, resume=True, max_rounds=3000)
```

## Validation

`validation.py` checks a finished plan. `make validation` takes the result of the last `make run` (it does not plan
again) and prints one line, for example
`plan of 2026-11-02, run at 2026-11-29 10:40, status: completed: 0 of 9 rules violated, 0 violations`; with
violations the numbers of the rules and their counts are named. Without a saved result it says to run `make run` first.

```bash
make validation                                          # one line
make validation ARGS="--show"                            # also print the rule table and the key figures
make validation ARGS="--save-to validation.xlsx"         # save both as Excel (sheets "rules" and "kpis")
```

| Rule | Checks |
|---|---|
| 1 | `ORDER_NO` per machine row and week starts at 1, no gaps, no duplicates |
| 2 | `RESOURCE_ROWID` is an active planning row of the step's resource |
| 3 | routing order: a step is not planned in an earlier week than the steps before it (started steps excepted) |
| 4a / 4b | the pieces of a step add up to the quantity; `QTY_ADJUSTMENT` fits |
| 5 | hours per machine and week are within the machine's weekly hours |
| 6a / 6b | material block and semi-finished parts are respected (started steps excepted) |
| 7 | every fixed row is in the plan unchanged |

The key figures (`kpis`) count steps planned and not planned, split steps, work orders and how many are late,
the utilisation per machine week and the setups saved by running the same part twice in a row.

In Python, for a plan that exists already:

```python
from validation import validation_tables

rules, kpis, details = validation_tables(plan_full_df, not_planned, steps_df)
details["5 hours per machine week within the machine's hours"]      # the rows that violate a rule
```

## Export

`export.py` saves the plan of the last `make run` (it does not plan again) as Excel file: the sheet `plan` with the
columns of `result_df`. The default name is `suggested_plan_<day>.xlsx` in the current folder; an existing file is
overwritten. Without a saved result it says to run `make run` first. If the run was not complete
(`max_rounds` or `aborted`) the file holds the plan up to the last complete round and the printed line warns.

```bash
make export                                              # suggested_plan_<day of the run>.xlsx
make export ARGS="--save-to my_plan.xlsx --show"         # another file, also print the result
```

In Python, for a plan that exists already:

```python
from export import export_plan

export_plan(result_df, "2026-11-02", state=state)
```

## Tests

```bash
make test      # runs all tests (uv run pytest)
```

The tests use tiny tables created in `tests/conftest.py` and never read the real or the example data. They cover:

- `data.py`: all nine tables are loaded, ID columns are text, a missing file raises an error.
- `open_steps.py`: the three rules, the remaining hours, saving only on request, and the own-table option.
- `capacities.py`: order of the settings (argument, environment, default), fixed subcontract days, own values
  (a week beats every week, closure days do not reduce them), an invalid own file, machine hours per week, and
  saving only on request.
- `waiting_status.py`: away until close date plus typical duration, flags per work order, own values, an invalid
  own file, and saving only on request.
- `previous_steps.py`: open and closed earlier steps, members, steps not in the master table, saving only on request.
- `machines.py`: one or several machines, steps without machine, own machines, an invalid own file, and saving only
  on request.
- `material.py`: material and semi-finished rules, blocks and their end dates, saving only on request.
- `step_timing.py`: splitting over weeks, full weeks, unknown capacity, and the date after a step.
- `progress.py`: booked and remaining hours, started steps, saving only on request.
- `planning_table.py`: the calculated table, own values (variant 2), the file as it is (variant 1), invalid own files.
- `first_steps.py`: which steps can start, ranking and ties, settings, started steps.
- `planner.py`: iterations, `max_rounds` and resuming, fixed steps (also from `planned_steps.xlsx`), invalid files.
- `run.py`: the pipeline with fake tables, settings (argument, environment, default), the result table, saving the result.
- `cache.py`: saving and loading the result of a run, missing and unreadable files.
- `validation.py`: the rules, the key figures, one line from the saved run, saving only on request.
- `export.py`: file name, overwriting, the saved run, the warning for an incomplete run.

## Makefile

| Command | Does |
|---|---|
| `make data` | loads all tables (checks that the data can be read) |
| `make open_steps` | lists the open steps of a day (`DAY=`, `ARGS=`) |
| `make capacities` | shows or saves capacities and waiting times (`DAY=`, `ARGS=`) |
| `make waiting_status` | shows or saves which work orders are away or waiting (`DAY=`, `ARGS=`) |
| `make previous_steps` | shows or saves which steps have an earlier step still open (`DAY=`, `ARGS=`) |
| `make machines` | shows or saves the allowed machines per step (`DAY=`, `ARGS=`) |
| `make material` | shows or saves the material and semi-finished blocks (`DAY=`, `ARGS=`) |
| `make progress` | shows or saves booked and remaining hours (`DAY=`, `ARGS=`) |
| `make planning_table` | shows or saves the planning table (`DAY=`, `ARGS=`; `--use-file-as-is`) |
| `make first_steps` | shows or saves the first steps per resource (`DAY=`, `ARGS=`; `--seed`) |
| `make run` | plans the day, prints one line and saves the result (`DAY=`, `ARGS=`; `--show`, `--seed`, `--use-file-as-is`) |
| `make validation` | checks the plan of the last run (`ARGS=`; `--show`, `--save-to`) |
| `make export` | saves the plan of the last run as `suggested_plan_<day>.xlsx` (`ARGS=`; `--save-to`, `--show`) |
| `make test` | runs all tests |

Only `make run` loads the tables and plans; `validation` and `export` need a `make run` before and use its saved
result. `run` itself needs no other command before. The commands for single tables are only views of the steps in
between.
