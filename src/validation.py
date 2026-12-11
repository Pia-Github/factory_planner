"""
validation.py
=============
Checks a finished plan: key figures (plan_kpis) and rules of the output format and of the planner (validate_plan).
 
Function map
------------
validation()                           checks the plan of the last run (make run): one line, tables on request
    load_run()                         the saved result (cache.py)
    validation_tables(...)             the two tables for a plan that exists already (use this in Python / notebook)
        validate_plan(...)             the rules; 0 violations expected
        plan_kpis(...)                 key figures: steps, weeks, work orders, lateness, utilisation, setups
 
Input
-----
plan_full_df, not_planned, steps_df    the result of run() (run.py); make validation reads it from the saved run (cache.py)
fixed                                  the fixed steps of the run: planned_steps.xlsx if there is one (see planner.py)
machine_week_cap                       weekly hours of a machine (capacities.py)
_df2_lookup                            department of a resource (first_steps.py)
df_1_order_to_work_order               PART_ID of a work order; df_4_z_planning_resource: active planning rows (data.py)
 
Usage in Python / notebook (no second run needed)
-------------------------------------------------
    result_df, not_planned, state, plan_full_df, steps_df = run("2026-11-02")
    rules, kpis, details = validation_tables(plan_full_df, not_planned, steps_df)
    details["5 hours per machine week within the machine's hours"]      # the rows that violate a rule
"""
import pandas as pd
 
from cache import describe_run, load_run
from capacities import machine_week_cap
from data import df_1_order_to_work_order, df_4_z_planning_resource
from first_steps import _df2_lookup
from planner import _planned_steps_from_file
 
 
# --------------------------------------------------------------------------------------------
# KPI overview
# --------------------------------------------------------------------------------------------
 
def plan_kpis(plan_full_df, not_planned, steps_df):
    """
    Key figures of a finished plan as a table (KPI, value, comment).
 
    Figures:
      steps: in the planning table, planned (incl. fixed rows), not planned (planning horizon / other reasons),
             marked as not to plan, split over several weeks;
      weeks: first and last planned ISO week;
      work orders: how many, completely planned, late against the due date (end of the last step = DATE_AFTER,
             due date = own due date WO_OWN_WANT_DATE, otherwise WO_DESIRED_WANT_DATE), days late;
      machines: utilisation per machine and week (planned hours / weekly hours of the machine, query 6) over all
             machines with a name; share of machine weeks above 100 %;
      setups: jobs on machines with a name and how many of them follow a job of the same part on the same machine
             and so need no new setup (README A7; not in forging, where every job needs its setup).
 
    Only work orders whose steps are all in the plan are judged for lateness. Work orders with steps outside the
    planning horizon or steps without an active resource are left out.
 
    Setups: the jobs of a machine are taken in the order of its week and ORDER_NO (a week's first job follows the
    last job of the week before). Pieces of the same split step that follow each other count as one job. Rows
    marked NOT_TO_PLAN are left out. The saved setups are only counted; the full setup time stays in the capacity
    check (README A7).
 
    Uses:    plan_full_df, not_planned, steps_df, machine_week_cap, _df2_lookup, df_1_order_to_work_order (PART_ID).
    Args:
        plan_full_df: all plan rows with all columns (run.py).
        not_planned:  steps without a plan, with REASON.
        steps_df:     the planning table of the run (after get_missing_info and add_material_info).
    Returns:
        DataFrame with the columns KPI, value, comment.
    """
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    rows = []
 
    def add(name, value, comment=""):
        rows.append((name, value, comment))
 
    steps_plan = plan_full_df.drop_duplicates(key)
    n_fixed = plan_full_df.loc[plan_full_df["ITERATION"] == 0, key].drop_duplicates().shape[0]
    horizon = int(not_planned["REASON"].eq("planning horizon reached").sum())
 
    add("steps in the planning table", len(steps_df))
    add("steps planned", len(steps_plan), f"{n_fixed} of them fixed")
    add("steps not planned: planning horizon", horizon)
    add("steps not planned: other reasons", len(not_planned) - horizon,
        "see not_planned['REASON'].value_counts()")
    if "NOT_TO_PLAN" in steps_df.columns:
        add("steps marked as not to plan", int(steps_df["NOT_TO_PLAN"].sum()), "they are planned as well")
    per_step = plan_full_df.groupby(key).size()
    add("steps split over several weeks", int((per_step > 1).sum()), f"{int((per_step - 1).clip(lower=0).sum())} extra rows")
    add("rows in the plan", len(plan_full_df))
 
    # Weeks of the plan.
    ok = plan_full_df.dropna(subset=["WEEK_YEAR", "WEEK_NUMBER"])
    monday_all = pd.to_datetime(ok["WEEK_YEAR"].astype(int).astype(str) + "-"
                                + ok["WEEK_NUMBER"].astype(int).astype(str).str.zfill(2) + "-1", format="%G-%V-%u")
    add("first / last planned week", f"{monday_all.min():%G-W%V} / {monday_all.max():%G-W%V}")
 
    # Work orders and lateness.
    due_col = "WO_OWN_WANT_DATE" if "WO_OWN_WANT_DATE" in steps_df.columns else "WO_DESIRED_WANT_DATE"
    wo = steps_df.groupby("WORKORDER_BASE_ID").agg(due=(due_col, "first"), n_steps=("SEQUENCE_NO", "size"))
    wo["n_planned"] = steps_plan.groupby("WORKORDER_BASE_ID").size().reindex(wo.index).fillna(0)
    full = wo[wo["n_planned"] == wo["n_steps"]].copy()
    full["end"] = plan_full_df.groupby("WORKORDER_BASE_ID")["DATE_AFTER"].max().reindex(full.index)
    judged = full.dropna(subset=["due", "end"])
    days_late = (pd.to_datetime(judged["end"]) - pd.to_datetime(judged["due"])).dt.days
    late = days_late[days_late > 0]
    add("work orders", len(wo))
    add("work orders completely planned", len(full))
    add("work orders late", len(late), f"{100 * len(late) / max(len(judged), 1):.0f} % of {len(judged)} judged (with due date)")
    add("days late (median / max)", f"{late.median():.0f} / {late.max():.0f}" if len(late) else "-",
        "end of the last step vs. due date, late work orders only")
 
    # Utilisation per machine and week (machines with a name).
    named = plan_full_df[plan_full_df["MACHINE"].notna() & plan_full_df["TOTAL_HRS"].notna()].dropna(
        subset=["WEEK_YEAR", "WEEK_NUMBER"])
    monday = pd.to_datetime(named["WEEK_YEAR"].astype(int).astype(str) + "-"
                            + named["WEEK_NUMBER"].astype(int).astype(str).str.zfill(2) + "-1", format="%G-%V-%u")
    hours = named.groupby(["RESOURCE", "MACHINE", monday.rename("MONDAY")])["TOTAL_HRS"].sum()
    cap = pd.Series([machine_week_cap(r, m, d) for r, m, d in hours.index], index=hours.index)
    use = (hours / cap).where(cap > 0).dropna()
    add("machine weeks (with known hours)", len(use))
    add("utilisation per machine week (mean / median)", f"{100 * use.mean():.0f} % / {100 * use.median():.0f} %",
        "planned hours / hours of the machine; the last weeks of the horizon are only partly filled")
    add("machine weeks above 100 %", int((use > 1.005).sum()))
 
    # Setups: a job right after a job of the same part on the same machine needs no new setup (A7).
    seq = plan_full_df[plan_full_df["MACHINE"].notna()].dropna(subset=["WEEK_YEAR", "WEEK_NUMBER"]).copy()
    if "NOT_TO_PLAN" in seq.columns:
        seq = seq[~seq["NOT_TO_PLAN"].fillna(False).astype(bool)]
    seq["_MONDAY"] = pd.to_datetime(seq["WEEK_YEAR"].astype(int).astype(str) + "-"
                                    + seq["WEEK_NUMBER"].astype(int).astype(str).str.zfill(2) + "-1", format="%G-%V-%u")
    seq = seq.sort_values(["RESOURCE", "MACHINE", "_MONDAY", "ORDER_NO"], kind="stable")
    seq["_STEP"] = seq["WORKORDER_BASE_ID"].astype(str) + "|" + seq["SEQUENCE_NO"].astype(str)
    machine_key = [seq["RESOURCE"], seq["MACHINE"]]
    jobs = seq[seq["_STEP"] != seq.groupby(machine_key)["_STEP"].shift()].copy()   # pieces in a row = one job
    part_of = df_1_order_to_work_order.drop_duplicates("WORK_ORDER").set_index("WORK_ORDER")["PART_ID"]
    jobs["_PART"] = jobs["WORKORDER_BASE_ID"].map(part_of)
    prev_part = jobs.groupby([jobs["RESOURCE"], jobs["MACHINE"]])["_PART"].shift()
    dept, _ = _df2_lookup()
    forging = jobs["RESOURCE"].map(dept).astype(str).str.strip().str.lower().isin(["forgia", "forging"])    
    saved = jobs["_PART"].notna() & (jobs["_PART"] == prev_part) & ~forging
    saved_hours = pd.to_numeric(jobs.loc[saved, "SETUP_HRS"], errors="coerce").fillna(0).sum() if "SETUP_HRS" in jobs.columns else float("nan")
    add("jobs on machines with a name", len(jobs), "pieces of the same split step in a row count once; NOT_TO_PLAN left out")
    add("setups saved (same part right after the same part)", int(saved.sum()),
        f"{100 * saved.sum() / max(len(jobs), 1):.0f} % of the jobs; {saved_hours:.1f} setup hours that are not deducted "
        f"from the capacity (A7); not in forging")
 
    return pd.DataFrame(rows, columns=["KPI", "value", "comment"])
 
 
# --------------------------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------------------------
 
def validate_plan(plan_full_df, fixed=None):
    """
    Checks a finished plan against the rules of the output format and the planner's own rules.
 
    Rules (0 violations expected):
      1  ORDER_NO per RESOURCE_ROWID and week: starts at 1, no gaps, no duplicates
      2  RESOURCE_ROWID is an active planning row (ACTIVE_PLANNER) of the resource of the step
      3  routing order: a step is not planned in an earlier week than the steps before it in the same work order
         (started steps are left out: they ignore open earlier steps on purpose)
      4a quantities: the pieces of a step add up to END_QTY - DONE_QTY (steps of the planner, not fixed rows)
      4b QTY_ADJUSTMENT = END_QTY - quantity of the row
      5  capacity: hours per machine and week are within the weekly hours of the machine (query 6; machines
         with known hours only)
      6a material (A15): a step with a material block does not start before MATERIAL_NOT_BEFORE (started steps
         are left out)
      6b semi-finished parts (A8): a consumer does not start before the last step of its producers has ended
         (started steps are left out)
      7  fixed rows: every row of `fixed` is in the plan unchanged (week, machine row, QTY_ADJUSTMENT); only
         checked if `fixed` is given. ORDER_NO is renumbered on purpose and is not compared.
    Known deviations that are not checked: subcontract durations are measured (README A6), the weekend milling
    job (A12) is only covered by the splitting of long steps.
 
    Uses:    columns of plan_full_df (see plan_iterations), df_4_z_planning_resource, machine_week_cap.
    Args:
        plan_full_df: all plan rows with all columns (run.py).
        fixed:        the fixed input of the run (or None).
    Returns:
        (summary, details): summary = DataFrame (rule, checked, violations, examples); details = dict
        {rule: DataFrame of the violations}.
    """
    key = ["WORKORDER_BASE_ID", "SEQUENCE_NO"]
    plan = plan_full_df.copy()
    plan["_MONDAY"] = pd.to_datetime(
        plan["WEEK_YEAR"].astype("Int64").astype(str) + "-" + plan["WEEK_NUMBER"].astype("Int64").astype(str).str.zfill(2) + "-1",
        format="%G-%V-%u", errors="coerce")
    plan["_SEQ"] = pd.to_numeric(plan["SEQUENCE_NO"], errors="coerce")
 
    has_booked = {"BOOKED_SETUP_H", "BOOKED_RUN_H"} <= set(plan.columns)
    plan["_STARTED"] = ((plan["BOOKED_SETUP_H"].fillna(0) > 0) | (plan["BOOKED_RUN_H"].fillna(0) > 0)) if has_booked else False
    started_keys = set(map(tuple, plan.loc[plan["_STARTED"], key].drop_duplicates().to_numpy()))
 
    summary, details = [], {}
 
    def record(rule, checked, bad, label=None):
        """Stores the result of one rule: bad = DataFrame of violations (may be empty)."""
        details[rule] = bad
        ex = ""
        if len(bad):
            cols = [c for c in key if c in bad.columns]
            ex = "; ".join(" ".join(map(str, r)) for r in bad[cols].head(3).to_numpy()) if cols else str(bad.head(3).index.tolist())
        summary.append((rule, checked, len(bad), ex))
 
    # 1. ORDER_NO per machine row and week.
    stat = plan.groupby(["RESOURCE_ROWID", "WEEK_YEAR", "WEEK_NUMBER"])["ORDER_NO"].agg(
        n="size", lo="min", hi="max", uniq="nunique")
    record("1 ORDER_NO 1..n per machine row and week", len(stat),
           stat[(stat["lo"] != 1) | (stat["hi"] != stat["n"]) | (stat["uniq"] != stat["n"])].reset_index())
 
    # 2. RESOURCE_ROWID belongs to an active planning row of the resource.
    act = df_4_z_planning_resource[df_4_z_planning_resource["ACTIVE_PLANNER"].astype(str).str.lower().isin(["true", "1"])]
    valid = set(zip(act["RESOURCE_ID"].astype(str).str.strip().str.lstrip("0"), pd.to_numeric(act["ROWID"])))
    pairs = list(zip(plan["RESOURCE"].astype(str), pd.to_numeric(plan["RESOURCE_ROWID"])))
    record("2 RESOURCE_ROWID is an active row of the resource", len(plan), plan[[p not in valid for p in pairs]])
 
    # 3. Routing order by week.
    steps = (plan.groupby(key + ["_SEQ"]).agg(first=("_MONDAY", "min"), last=("_MONDAY", "max")).reset_index()
                 .sort_values(["WORKORDER_BASE_ID", "_SEQ"]))
    steps["prev_last"] = steps.groupby("WORKORDER_BASE_ID")["last"].transform(lambda s: s.cummax().shift())
    bad = steps[steps["first"] < steps["prev_last"]]
    bad = bad[[tuple(r) not in started_keys for r in bad[key].to_numpy()]]
    record("3 routing order (week not before earlier steps)", len(steps), bad)
 
    # 4. Quantities.
    rows = plan[(plan["ITERATION"] > 0) & plan["END_QTY"].notna()]
    sums = rows.groupby(key).agg(total=("PIECE_QTY", "sum"), end=("END_QTY", "first"),
                                 done=("DONE_QTY", "first")).reset_index()
    record("4a pieces add up to END_QTY - DONE_QTY", len(sums),
           sums[(sums["total"] - (sums["end"] - sums["done"].fillna(0))).abs() > 0.5])
    record("4b QTY_ADJUSTMENT = END_QTY - quantity of the row", len(rows),
           rows[(rows["QTY_ADJUSTMENT"] - (rows["END_QTY"] - rows["PIECE_QTY"])).abs() > 0.5])
 
    # 5. Capacity per machine and week.
    named = plan[plan["MACHINE"].notna() & plan["TOTAL_HRS"].notna() & plan["_MONDAY"].notna()]
    hours = named.groupby(["RESOURCE", "MACHINE", "_MONDAY"])["TOTAL_HRS"].sum()
    cap = pd.Series([machine_week_cap(r, m, d) for r, m, d in hours.index], index=hours.index)
    known = cap.notna()
    over = pd.DataFrame({"hours": hours, "capacity": cap})[known & (hours > cap + 0.01)].reset_index()
    record("5 hours per machine week within the machine's hours", int(known.sum()), over)
 
    # 6a. Material block.
    if "MATERIAL_NOT_BEFORE" in plan.columns:
        m = plan[plan["MATERIAL_NOT_BEFORE"].notna() & (plan["ITERATION"] > 0) & ~plan["_STARTED"]]
        record("6a material: not before MATERIAL_NOT_BEFORE", len(m), m[m["PLANNING_DATE"] < m["MATERIAL_NOT_BEFORE"]])
    else:
        record("6a material: not before MATERIAL_NOT_BEFORE", 0, pd.DataFrame())
 
    # 6b. Semi-finished parts before their consumers.
    if "SEMI_PRODUCERS" in plan.columns:
        end_of = plan.groupby("WORKORDER_BASE_ID")["DATE_AFTER"].max()
        c = plan[(plan["SEMI_PRODUCERS"].map(len) > 0) & (plan["ITERATION"] > 0) & ~plan["_STARTED"]]
        c = c.groupby(key).agg(start=("PLANNING_DATE", "min"), producers=("SEMI_PRODUCERS", "first")).reset_index()
        if c.empty:
            record("6b semi-finished: consumer after its producers", 0, c)
        else:
            ends = [max([end_of[p] for p in t if p in end_of], default=pd.NaT) for t in c["producers"]]
            c["producers_end"] = pd.to_datetime(pd.Series(ends, index=c.index))
            record("6b semi-finished: consumer after its producers", len(c), c[c["start"] < c["producers_end"]])
    else:
        record("6b semi-finished: consumer after its producers", 0, pd.DataFrame())
 
    # 7. Fixed rows unchanged.
    if fixed is not None and len(fixed):
        cols7 = ["WEEK_YEAR", "WEEK_NUMBER", "RESOURCE_ROWID", "QTY_ADJUSTMENT"]
        fx = fixed[key + cols7].copy()
        fx["SEQUENCE_NO"] = pd.to_numeric(fx["SEQUENCE_NO"]).astype("Int64").astype(str)
        got = plan[key + cols7].copy()
        got["SEQUENCE_NO"] = pd.to_numeric(got["SEQUENCE_NO"]).astype("Int64").astype(str)
        for col in cols7:
            fx[col] = pd.to_numeric(fx[col]).astype(float)
            got[col] = pd.to_numeric(got[col]).astype(float)
        mm = fx.merge(got, on=key + ["WEEK_YEAR", "WEEK_NUMBER", "RESOURCE_ROWID"], how="left",
                      suffixes=("", "_PLAN"), indicator=True)
        record("7 fixed rows are in the plan unchanged", len(fx),
               mm[(mm["_merge"] != "both") | ((mm["QTY_ADJUSTMENT"] - mm["QTY_ADJUSTMENT_PLAN"]).abs() > 0.5)])
    else:
        record("7 fixed rows are in the plan unchanged (no fixed input)", 0, pd.DataFrame())
    return pd.DataFrame(summary, columns=["rule", "checked", "violations", "examples"]), details
 
 
# --------------------------------------------------------------------------------------------
# Both tables, whole run
# --------------------------------------------------------------------------------------------
 
def validation_tables(plan_full_df, not_planned, steps_df, fixed=None):
    """
    The rule table and the KPI table of a plan that exists already (output of run()).
 
    Args:
        plan_full_df, not_planned, steps_df: see run.py.
        fixed: the fixed steps of the run; None = planned_steps.xlsx if there is one (as in the planner).
    Returns:
        (rules, kpis, details): rules = DataFrame (rule, checked, violations, examples), kpis = DataFrame
        (KPI, value, comment), details = dict {rule: DataFrame of the violating rows}.
    """
    if fixed is None:
        fixed = _planned_steps_from_file()
    rules, details = validate_plan(plan_full_df, fixed=fixed)
    kpis = plan_kpis(plan_full_df, not_planned, steps_df)
    return rules, kpis, details
 
 
def validation(show=False, save_to=None, cache_path=None):
    """
    Checks the plan of the last run (make run, saved by cache.py); nothing is planned again. A one-line summary of the
    rule violations is always printed; the tables are shown or saved only if you ask for it (show, save_to).
 
    Args:
        show:       True = print the rule table and the KPI table.
        save_to:    path of an Excel file; the sheets "rules" and "kpis" are saved there (without index).
        cache_path: file of the saved run; default .cache/last_run.pkl.
    Returns:
        (rules, kpis, details) as in validation_tables.
    Raises:
        FileNotFoundError if there is no saved run yet.
    """
    cached = load_run(cache_path)
    rules, kpis, details = validation_tables(cached["plan_full_df"], cached["not_planned"], cached["steps_df"])
 
    violated = rules[rules["violations"] > 0]
    names = ", ".join(f"{r.rule.split()[0]} ({r.violations})" for r in violated.itertuples())
    print(f"{describe_run(cached)}: {len(violated)} of {len(rules)} rules violated, {int(rules['violations'].sum())} "
          f"violations" + (f": {names}" if len(violated) else ""))
 
    if show:
        with pd.option_context("display.max_columns", None, "display.width", 250, "display.max_colwidth", 80):
            print(rules)
            print(kpis)
    if save_to is not None:
        with pd.ExcelWriter(save_to) as writer:
            rules.to_excel(writer, sheet_name="rules", index=False)
            kpis.to_excel(writer, sheet_name="kpis", index=False)
        print(f"saved: {save_to}")
    return rules, kpis, details
 
 
if __name__ == "__main__":
    import argparse
 
    parser = argparse.ArgumentParser(description="Check the plan of the last run (make run): rules and key figures.")
    parser.add_argument("--show", action="store_true", help="print the rule table and the KPI table")
    parser.add_argument("--save-to", default=None, help="save both tables as an Excel file")
    args = parser.parse_args()
 
    try:
        validation(show=args.show, save_to=args.save_to)
    except FileNotFoundError as error:
        raise SystemExit(str(error))