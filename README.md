# Perforation Optimizer

This [PERD](https://perd.app) workflow screens perforation and cluster designs for one oil well. It adapts [PerfoSim Pro v3](https://github.com/warexxoft-alt/Perforation-Optimization) by warexxoft-alt, a Streamlit framework for perforation and hydraulic fracture design calibrated to Niger Delta wells. The original README is in [docs/UPSTREAM_README.md](docs/UPSTREAM_README.md), its changelog in [docs/UPSTREAM_CHANGELOG.md](docs/UPSTREAM_CHANGELOG.md), and the original code keeps its folders. The source of this workflow is public at [Mechtanium/perd-perforation-optimizer](https://github.com/Mechtanium/perd-perforation-optimizer).

## Method

The design of a perforated completion has seven variables. These are the shot density, the phasing angle, the penetration depth, the hole diameter, the underbalance, the cluster spacing and the number of clusters. The workflow judges a design with fast analytic correlations from the original code.

- **Perforation skin.** The semianalytical model of Karakas and Tariq (SPE 18247) splits the skin of the perforations into a plane-flow part, a vertical convergence part and a wellbore part, $s_p = s_H + s_V + s_{wb}$. Damage, crushed-zone and non-Darcy skins are added to it.
- **Inflow and decline.** A pseudo-steady radial Darcy model turns the total skin into a productivity index, and a hyperbolic Arps decline gives the recovery and the cash flow.
- **Constraints.** Six constraints cover sand control, casing stress, the clearance between shots, the length of the cluster interval, a fluid divergence limit and a no-regret floor at the productivity of a reference completion.
- **Search.** NSGA-II (Deb and others, 2002) with constrained domination (Deb, 2000) searches eight objectives at once. It maximises the productivity index, the recovery (EUR), the net present value (NPV) and the stimulated volume, and it minimises the skin, the cost, the fluid divergence index and the sand risk. An optional L-BFGS-B pass polishes eight designs of the final front.
- **Surrogates.** Regressors learn a simulated answer, such as the productivity index, from eight well and perforation inputs of synthetic wells. The models are the ordinary least squares model, a blend of a random forest and gradient boosting, and Kriging (a Gaussian process).

The correlations are simplified. They suit screening, comparison and teaching, and a completion engineer should review any design before field use.

## Operations

| Operation | Purpose | Answer |
| --- | --- | --- |
| `skin` | Karakas and Tariq skin of one design, with the published worked example as default | JSON text |
| `simulate` | Coupled simulation of one well with skin, inflow, decline and economics | JSON text with a 20-year rate forecast |
| `optimize` | Constrained NSGA-II search with a random-search and a reference benchmark | A stream of generations, Pareto designs and benchmark rows |
| `surrogates` | Surrogate models trained on synthetic or uploaded wells and scored on held-out wells | A stream of scores |
| `evaluate_designs` | Objectives and constraint violation of a stream of designs | A stream with one row per design |
| `rank_designs` | A stream of designs ranked by NPV, feasible designs first | CSV text |

The page runs the first four operations. It shows the convergence of the search, the benchmarks beside the best designs, the published skin example beside the computed one, and the held-out scores of the surrogates.

## Input data

The workflow needs no file. The reservoir inputs have defaults from the original code, and the surrogates train on synthetic wells. An own table of wells for the surrogates has the columns `spf`, `phasing`, `pen_depth_in`, `hole_dia_in`, `permeability_mD`, `net_pay_ft`, `initial_pressure_psi`, `oil_viscosity_cp` and the target column, which is `PI_stb_day_psi`, `S_total`, `EUR_MMbbl` or `NPV_MM`.

## A file of your own

On the tab of the surrogates, press **Own wells**. The button offers the JSON files of PERD's file manager, and the operations read the chosen one themselves. A file is a list of records with the names of the columns above, such as `[{"spf": 6, "phasing": 60, "pen_depth_in": 14.0, ...}]`. `python tools/to_json.py table.csv` turns a CSV file into one. In a call from Python, pass a connected file as `data`, or CSV text as `table`.

## Data and terms

All data come from the code of the original repository. Its generator draws synthetic wells from distributions that its authors describe as calibrated to published Niger Delta studies, and its coupled simulator computes the answers. No field data are included. The synthetic wells carry no terms beyond the licence of the code.

## Results

### Reproduction of the published skin example

The original validates its skin model against the worked example of Bell, Snider and Barker, "Perforating", SPE Monograph 16, section 13-7.2.1. The example has a wellbore radius of 0.328 ft, 2 shots per ft, holes of 0.5 in, a penetration of 8 in, 180 degree phasing and an anisotropy of $k_H/k_V = 10$.

| Skin | Published | This workflow |
| --- | --- | --- |
| Plane-flow $s_H$ | -0.4 | -0.42 |
| Vertical $s_V$ | 4.3 | 4.30 |
| Wellbore $s_{wb}$ | 0.1 | 0.12 |
| Perforation $s_p$ | 4.0 | 4.00 |

The published values are rounded to one decimal, and the computed ones agree within that rounding.

### NSGA-II against its benchmarks

The search ran with the default reservoir and settings, 80 designs over 60 generations, for seeds 1, 2 and 3. The random search drew 4,880 designs, the number of evaluations of NSGA-II. The reference completion is the design of the no-regret constraint.

| Measure | NSGA-II | Random search | Reference design |
| --- | --- | --- | --- |
| Best feasible NPV, M$ | 138.6 | 135.4 to 136.5 | 97.8, infeasible |
| Best feasible PI, STB/d/psi | 0.794 | 0.781 to 0.784 | 0.574 |
| Lowest feasible skin | 2.97 | 3.11 to 3.16 | 7.08 |
| Joint hypervolume | 0.15 to 0.17 | 0.23 to 0.27 | not applicable |

NSGA-II finds the best single designs, with an NPV about 2 % higher than the best random design and a far better result than the reference completion, which breaks the sand-control constraint. The gain over random search is small, because the analytic objectives are smooth and their best values often lie at the edges of the design ranges, where random designs also come close. The random search covers more of the objective space, as measured by the joint hypervolume on one common scale. NSGA-II keeps only 80 designs, while the non-dominated set of thousands of random designs is larger in eight objectives.

### Surrogates on held-out wells

The surrogates trained on 80 % of 500 synthetic wells and were scored on the other 20 %, for data seeds 1, 2 and 3. The held-out wells take no part in the fitting or the scaling. The table gives the R² on the held-out wells.

| Model | PI | NPV |
| --- | --- | --- |
| Mean benchmark | -0.04 to 0.00 | -0.04 to 0.00 |
| OLS linear model | 0.38 to 0.74 | -0.46 to 0.74 |
| Random forest and boosting | -1.16 to 0.88 | -5.62 to 0.88 |
| Kriging | 0.56 to 0.98 | -0.06 to 0.97 |

Kriging is the best model on all seeds and targets except the NPV of data seed 2, where no model beats the mean benchmark. On the other two seeds it explains more than 93 % of the variance. Data seed 2 contains one well with a productivity index of 38 STB/d/psi, five times the 99th percentile. The boosting part of the blend extrapolates from it to similar held-out wells, and all models score poorly on that seed. The surrogates are thus useful within the bulk of the data and unreliable near rare extreme wells. The surrogates do not drive the NSGA-II search, which evaluates the analytic objectives directly.

The numbers come from [docs/evidence.py](docs/evidence.py).

## Differences from the original

- **Scope.** The workflow serves the skin model, the single-well simulator, the NSGA-II search and three surrogate models. The Streamlit app, the file readers, the hydraulic fracture design, the statistics console, the figures and the report export stay in the repository unchanged but are not part of the workflow.
- **PINN left out.** The physics term of the original PINN reads the input columns in a different order from the features it receives, so it penalises the network towards a meaningless target. The PINN therefore is not offered.
- **Benchmarks.** The random search, the reference comparison, the joint hypervolume and the held-out mean benchmark are new.
- **Skin at 0 degrees.** The original used the penetration as the effective wellbore radius at 0 degree phasing, while Karakas and Tariq use a quarter of it. The rework applies the published value. The optimiser never reaches 0 degrees.
- **Phasing check.** The `skin` operation accepts only the six angles with published coefficients. The simulator still takes the nearest angle, as in the original.
- **Tests.** The original tests of the method run in `tests/upstream/`. Its tests of the Streamlit app and the Plotly figures moved to `docs/upstream_tests/`, because the workflow does not install those packages.

## Limits

- The sand risk of the single-well simulator often reaches its cap of 5, because its critical drawdown formula returns zero for common stress states. The optimiser uses a separate sand risk formula that depends on the design.
- The number of clusters is a continuous variable in the search, and the stage count follows from it.
- Several correlations, such as the cleanup efficiency, the fluid divergence index and the cost model, are simple forms chosen by the original authors and not calibrated to field data.

## Credits and licence

PerfoSim Pro v3 is the work of warexxoft-alt, published at [github.com/warexxoft-alt/Perforation-Optimization](https://github.com/warexxoft-alt/Perforation-Optimization) under the GNU General Public License version 2. This workflow is a derivative work and is released under the same licence, in the [LICENSE](LICENSE) file. The workflow runs as a hosted service, and its complete source is public at [Mechtanium/perd-perforation-optimizer](https://github.com/Mechtanium/perd-perforation-optimizer). The original README states academic and research use and no warranty for field decisions, and the same caution applies here.
