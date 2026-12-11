.PHONY: data open_steps capacities waiting_status previous_steps machines material progress planning_table first_steps run validation export test
 
# Day x of the plan; change it here or on the command line (make open_steps DAY=2026-11-09).
DAY ?= 2026-11-02
 
data:
	uv run python src/data.py
 
open_steps:
	uv run python src/open_steps.py --day $(DAY) $(ARGS)
 
capacities:
	uv run python src/capacities.py --day $(DAY) $(ARGS)
 
waiting_status:
	uv run python src/waiting_status.py --day $(DAY) $(ARGS)
 
previous_steps:
	uv run python src/previous_steps.py --day $(DAY) $(ARGS)
 
machines:
	uv run python src/machines.py --day $(DAY) $(ARGS)
 
material:
	uv run python src/material.py --day $(DAY) $(ARGS)
 
progress:
	uv run python src/progress.py --day $(DAY) $(ARGS)
 
planning_table:
	uv run python src/planning_table.py --day $(DAY) $(ARGS)
 
first_steps:
	uv run python src/first_steps.py --day $(DAY) $(ARGS)
 
run:
	uv run python src/run.py --day $(DAY) $(ARGS)
 
validation:
	uv run python src/validation.py $(ARGS)
 
export:
	uv run python src/export.py $(ARGS)
 
test:
	uv run pytest