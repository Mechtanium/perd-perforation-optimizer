"""The page of the Perforation Optimizer, with the reservoir and the settings on the left.

The Optimize tab runs ``optimize`` and sets NSGA-II beside a random search of
the same size and a reference completion. The Skin check tab reproduces the
published Karakas and Tariq example. The Single well tab runs ``simulate``,
and the Surrogates tab scores regressors on held-out wells.
"""

import json

import perdlit as pl

import perforation_optimizer as po
from workflow import optimize, simulate, skin, surrogates

RESERVOIR_FIELDS = [
    ("permeability_md", "Permeability (mD)", 1.0),
    ("net_pay_ft", "Net pay (ft)", 1.0),
    ("viscosity_cp", "Oil viscosity (cP)", 0.1),
    ("oil_fvf", "Oil formation volume factor", 0.01),
    ("drainage_radius_ft", "Drainage radius (ft)", 10.0),
    ("wellbore_radius_ft", "Wellbore radius (ft)", 0.01),
    ("reservoir_pressure_psi", "Reservoir pressure (psi)", 50.0),
    ("damage_skin", "Damage skin", 0.5),
    ("min_horizontal_stress_psi", "Minimum horizontal stress (psi)", 50.0),
    ("ucs_mpa", "Rock strength UCS (MPa)", 1.0),
    ("decline_per_year", "Initial decline (1/year)", 0.01),
    ("arps_b", "Arps b exponent", 0.1),
]


def run_line(run: pl.Run, idle: str) -> None:
    """The state of a run in words."""
    if run.state == "running":
        pl.caption("Running. The results fill in as the answers arrive.")
    elif run.state == "error":
        pl.markdown(f"**The run failed.** `{run.error}`")
    elif run.state == "done" and run.started_at and run.finished_at:
        pl.caption(f"Finished in {run.finished_at - run.started_at:.0f} s.")
    elif run.state == "detached":
        pl.caption("The page restarted during this run. Run it again for its results.")
    else:
        pl.caption(idle)


def result_of(run: pl.Run):
    """The parsed JSON answer of a finished unary run, or None."""
    if run.state == "done" and isinstance(run.result, str):
        return json.loads(run.result)
    return None


# --------------------------------------------------------------------- sidebar
with pl.sidebar:
    pl.header("Reservoir")
    reservoir = {
        name: pl.number_input(label, po.RESERVOIR[name][1], po.RESERVOIR[name][2], po.RESERVOIR[name][0], step, key=name)
        for name, label, step in RESERVOIR_FIELDS
    }
    pl.header("Optimizer")
    population = pl.number_input("Population (even)", 8, 400, 80, 2, key="population")
    generations = pl.number_input("Generations", 1, 500, 60, 5, key="generations")
    seed = pl.number_input("Random seed", 0, 2**31 - 1, 42, 1, key="seed")
    constrained = pl.checkbox("Enforce the six constraints", True, key="constrained", help="Sand control, casing integrity, shot clearance, interval length, divergence limit and a no-regret productivity floor.")
    refine = pl.checkbox("Local refinement of the front", True, key="refine", help="Polishes eight Pareto designs with L-BFGS-B after the search.")
    with pl.expander("Design ranges"):
        bounds = pl.text_area("Bounds as JSON", "", key="bounds", help='Optional, for example {"cluster_spacing_ft": [20, 40], "spf": [6, 16]}. Ranges must lie inside the defaults.', monospace=True)

# ------------------------------------------------------------------------ page
pl.title("Perforation Optimizer")
pl.markdown(
    "Screening of **perforation and cluster designs** for one well. A constrained NSGA-II search trades off productivity, recovery, NPV, stimulated volume, skin, cost, fluid divergence and sand risk over seven design variables. "
    "The physics are the fast analytic correlations of PerfoSim Pro v3, so the results suit screening and teaching, not a final completion design."
)

opt_tab, skin_tab, well_tab, sur_tab = pl.tabs(["Optimize", "Skin check", "Single well", "Surrogates"], key="tabs")

with opt_tab:
    run = pl.button("Run NSGA-II", callable=optimize, kwargs={**reservoir, "bounds": bounds, "population": population, "generations": generations, "seed": seed, "constrained": constrained, "refine": refine}, key="optimize")
    run_line(run, "The default search of 80 designs over 60 generations takes about 30 seconds.")
    pl.progress(run, total=generations, field=1, where=(0, "generation"), text="Generation")

    def bench(name: str) -> list:
        return [(0, "benchmark"), (8, name)]

    cols = pl.columns(3)
    cols[0].metric("Best feasible NPV, NSGA-II (M$)", run, field=2, fmt=".1f", where=bench("Best NPV (M$)"))
    cols[1].metric("Best feasible NPV, random search (M$)", run, field=3, fmt=".1f", where=bench("Best NPV (M$)"))
    cols[2].metric("NPV of the reference design (M$)", run, field=4, fmt=".1f", where=bench("Best NPV (M$)"))
    pl.caption("The random search draws as many designs as NSGA-II evaluates. The reference design has 12 shots per ft, 120 degree phasing, 18 in penetration, 0.45 in holes, -500 psi underbalance and 5 clusters 30 ft apart, and with the default reservoir it breaks the sand-control constraint.")

    pl.subheader("Benchmarks")
    pl.feed(run, fields=[8, 2, 3, 4], labels=["Measure", "NSGA-II", "Random search", "Reference design"], where=(0, "benchmark"), height=240, key="benchmarks", empty="The benchmarks appear after the search.")
    pl.caption("The joint hypervolume measures the share of the scaled objective space that the feasible front dominates, on one scale for both methods. With eight objectives the many non-dominated random designs often cover more of it than the 80 designs of NSGA-II, while NSGA-II finds the better extremes.")

    pl.subheader("Convergence")
    pl.line_chart(run, x=1, y=[2, 3], where=(0, "generation"), labels=["Generation", "Fraction"], legend=["Hypervolume (own scale)", "Feasible share"], key="convergence")

    pl.subheader("Pareto designs, best NPV first")
    pl.feed(run, fields=[1, 2, 3, 4, 5, 6, 7], labels=["Rank", "NPV (M$)", "PI (STB/d/psi)", "EUR (MMbbl)", "Skin", "Sand risk", "Cost (M$)"], where=(0, "design"), height=320, key="designs", empty="The designs appear after the search.")
    designs = [row for row in run.outputs if isinstance(row, (list, tuple)) and row[0] == "design"] if run.state == "done" else []
    if designs:
        pl.markdown("**Design of rank 1**")
        best = json.loads(designs[0][8])
        pl.table([[label, f"{best[name]:.3g}"] for name, label in zip(po.DESIGN, po.DESIGN_LABELS)])
        header = list(best)
        lines = [",".join(header)] + [",".join(str(json.loads(row[8])[h]) for h in header) for row in designs]
        pl.download("Download the Pareto designs", "\n".join(lines).encode(), filename="pareto_designs.csv", mime="text/csv", key="pareto_csv")

with skin_tab:
    pl.markdown("The Karakas and Tariq perforation skin, $s_p = s_H + s_V + s_{wb}$, with the worked example of SPE Monograph 16 as default. The published answer is $s_H = -0.4$, $s_V = 4.3$, $s_{wb} = 0.1$ and $s_p = 4.0$.")
    a, b, c, d = pl.columns(4)
    s_spf = a.number_input("Shots per ft", 0.1, 30.0, 2.0, 0.5, key="s_spf")
    s_pen = b.number_input("Penetration (in)", 1.0, 60.0, 8.0, 1.0, key="s_pen")
    s_hole = c.number_input("Hole diameter (in)", 0.1, 2.0, 0.5, 0.05, key="s_hole")
    s_rw = d.number_input("Wellbore radius (ft)", 0.1, 1.0, 0.328, 0.01, key="s_rw")
    a, b, c = pl.columns(3)
    s_kh = a.number_input("Horizontal permeability (mD)", 0.001, 100000.0, 100.0, 10.0, key="s_kh")
    s_kv = b.number_input("Vertical permeability (mD)", 0.0001, 100000.0, 10.0, 1.0, key="s_kv")
    s_ph = c.selectbox("Phasing (deg)", [180.0, 120.0, 90.0, 60.0, 45.0, 0.0], key="s_ph")
    srun = pl.button("Compute the skin", callable=skin, kwargs={"spf": s_spf, "penetration_in": s_pen, "hole_diameter_in": s_hole, "wellbore_radius_ft": s_rw, "kh_md": s_kh, "kv_md": s_kv, "phasing_deg": s_ph}, key="skin")
    run_line(srun, "The computation takes less than a second.")
    answer = result_of(srun)
    if answer:
        cols = pl.columns(4)
        for col, key, label in zip(cols, ("S_H", "S_V", "S_wb", "S_KT"), ("Plane-flow skin", "Vertical skin", "Wellbore skin", "Perforation skin")):
            published = answer.get("published", {}).get(key)
            col.metric(label, f"{answer[key]:.2f}", delta=None if published is None else f"published {published:.1f}")

with well_tab:
    pl.markdown("The coupled simulation of the original for one well with skin, inflow, Arps decline and economics. The reservoir comes from the sidebar.")
    a, b, c, d = pl.columns(4)
    w_spf = a.number_input("Shots per ft", 1.0, 30.0, 12.0, 1.0, key="w_spf")
    w_ph = b.number_input("Phasing (deg)", 0.0, 180.0, 60.0, 15.0, key="w_ph")
    w_pen = c.number_input("Penetration (in)", 1.0, 60.0, 18.0, 1.0, key="w_pen")
    w_hole = d.number_input("Hole diameter (in)", 0.1, 2.0, 0.45, 0.05, key="w_hole")
    a, b, c, d = pl.columns(4)
    w_ub = a.number_input("Underbalance (psi)", -5000.0, 2000.0, -500.0, 50.0, key="w_ub")
    w_cs = b.number_input("Cluster spacing (ft)", 1.0, 500.0, 30.0, 5.0, key="w_cs")
    w_ncl = c.number_input("Clusters", 1.0, 50.0, 4.0, 1.0, key="w_ncl")
    w_nst = d.number_input("Stages", 1.0, 200.0, 20.0, 1.0, key="w_nst")
    wrun = pl.button(
        "Simulate the well",
        callable=simulate,
        kwargs={
            "permeability_md": reservoir["permeability_md"], "net_pay_ft": reservoir["net_pay_ft"], "viscosity_cp": reservoir["viscosity_cp"],
            "oil_fvf": reservoir["oil_fvf"], "reservoir_pressure_psi": reservoir["reservoir_pressure_psi"], "damage_skin": reservoir["damage_skin"],
            "spf": w_spf, "phasing_deg": w_ph, "penetration_in": w_pen, "hole_diameter_in": w_hole, "underbalance_psi": w_ub,
            "cluster_spacing_ft": w_cs, "n_clusters": w_ncl, "n_stages": w_nst,
        },
        key="simulate",
    )
    run_line(wrun, "The simulation takes less than a second.")
    well = result_of(wrun)
    if well:
        cols = pl.columns(4)
        cols[0].metric("Total skin", f"{well['S_total']:.2f}")
        cols[1].metric("PI (STB/d/psi)", f"{well['PI_stb_day_psi']:.3f}")
        cols[2].metric("EUR (MMbbl)", f"{well['EUR_MMbbl']:.2f}")
        cols[3].metric("NPV (M$)", f"{well['NPV_MM']:.1f}")
        pl.line_chart(well["forecast"], labels=["Years", "Oil rate (STB/d)"], key="forecast")
        pl.caption("The sand risk of this simulator often reaches its cap of 5, because its critical drawdown formula returns zero for common stresses. The optimizer uses a separate sand risk formula.")

with sur_tab:
    pl.markdown("Surrogate regressors learn a simulated answer from eight well and perforation inputs. They train on part of the synthetic wells and are scored on the held-out rest, beside the mean of the training wells as the simplest benchmark.")
    a, b, c = pl.columns(3)
    target = a.selectbox("Target", list(po.TARGETS), key="target")
    n_wells = b.number_input("Synthetic wells", 50, 5000, 500, 50, key="n_wells")
    data_seed = c.number_input("Data seed", 0, 2**31 - 1, 1, 1, key="data_seed")
    data = pl.get_data("Own wells (optional)", type="json", key="data", help="A list of records with the fields spf, phasing, pen_depth_in, hole_dia_in, permeability_mD, net_pay_ft, initial_pressure_psi, oil_viscosity_cp and the target, one per well. tools/to_json.py in the workflow's repository makes one from a CSV file.")
    mrun = pl.button("Train and score", callable=surrogates, kwargs={**({} if data is None else {"data": data}), "n_wells": n_wells, "data_seed": data_seed, "target": target, "seed": seed % 100000}, key="surrogates")
    run_line(mrun, "Training on 500 wells takes about 10 seconds. Kriging grows with the cube of the well count.")
    pl.feed(mrun, fields=[6, 2, 3, 4, 5], labels=["Model", "R² held out", "RMSE", "MAE", "Seconds"], where=(0, "score"), height=200, key="scores", empty="The scores appear after the training.")
    pl.caption("On 500 synthetic wells and three data seeds, Kriging reached a held-out R² of 0.56 to 0.98 for the productivity index, the forest and boosting blend 0.87 to 0.88 on two seeds and below zero on the third, the linear model 0.38 to 0.74 and the mean benchmark about 0. Rare wells with very high productivity explain the spread.")
