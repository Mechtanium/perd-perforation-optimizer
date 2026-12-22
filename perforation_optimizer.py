"""Perforation and cluster design for one well, after PerfoSim Pro v3.

This module wraps the method of the original repository, which stays in
``modules/`` and ``config.py``, and adds the checks and the benchmarks of the
PERD workflow. It imports without PERD.

The parts are these.

- The Karakas and Tariq perforation skin, checked against the worked example of SPE Monograph 16.
- A coupled single-well simulation with skin, inflow, Arps decline, economics and a sand risk ratio.
- A constrained NSGA-II search over seven perforation and cluster variables, compared with a random search of the same size and with a reference completion.
- Surrogate regressors trained on simulated wells and scored on held-out wells against a mean benchmark and a linear model.
"""

from __future__ import annotations

import io
import json
import math
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterator

import numpy as np

# --------------------------------------------------------------------- constants
#: The worked example of Bell, Snider and Barker, "Perforating", SPE Monograph
#: 16, section 13-7.2.1, with its published answer.
WORKED_EXAMPLE = {
    "spf": 2.0,
    "penetration_in": 8.0,
    "hole_diameter_in": 0.5,
    "wellbore_radius_ft": 0.328,
    "kh_md": 100.0,
    "kv_md": 10.0,
    "phasing_deg": 180.0,
}
PUBLISHED_SKIN = {"S_H": -0.4, "S_V": 4.3, "S_wb": 0.1, "S_KT": 4.0}

#: Phasing angles with published Karakas and Tariq coefficients.
KT_PHASINGS = (0.0, 45.0, 60.0, 90.0, 120.0, 180.0)

#: The seven decision variables, in the order of the original optimiser.
DESIGN = ("spf", "phasing_deg", "penetration_in", "hole_diameter_in", "underbalance_psi", "cluster_spacing_ft", "n_clusters")
DESIGN_LABELS = ("Shots per ft", "Phasing (deg)", "Penetration (in)", "Hole diameter (in)", "Underbalance (psi)", "Cluster spacing (ft)", "Clusters")

#: The reference completion of the original no-regret constraint.
REFERENCE_DESIGN = (12.0, 120.0, 18.0, 0.45, -500.0, 30.0, 5.0)

#: Reservoir inputs of the optimiser, with defaults from config.py and limits.
RESERVOIR = {
    "permeability_md": (150.0, 0.1, 10000.0),
    "net_pay_ft": (25.0, 1.0, 500.0),
    "viscosity_cp": (2.5, 0.1, 1000.0),
    "oil_fvf": (1.25, 1.0, 3.0),
    "drainage_radius_ft": (1320.0, 100.0, 10000.0),
    "wellbore_radius_ft": (0.354, 0.1, 1.0),
    "reservoir_pressure_psi": (3500.0, 500.0, 20000.0),
    "damage_skin": (4.0, 0.0, 50.0),
    "min_horizontal_stress_psi": (4200.0, 500.0, 30000.0),
    "ucs_mpa": (25.0, 1.0, 200.0),
    "decline_per_year": (0.35, 0.01, 3.0),
    "arps_b": (1.2, 0.0, 2.0),
}
_ORIGINAL_KEYS = {
    "permeability_md": "permeability_mD",
    "net_pay_ft": "net_pay_ft",
    "viscosity_cp": "oil_viscosity_cp",
    "oil_fvf": "oil_fvf",
    "drainage_radius_ft": "drainage_radius_ft",
    "wellbore_radius_ft": "wellbore_radius_ft",
    "reservoir_pressure_psi": "initial_pressure_psi",
    "damage_skin": "damage_skin",
    "min_horizontal_stress_psi": "min_h_stress_psi",
    "ucs_mpa": "UCS_MPa",
    "decline_per_year": "Di_yr",
    "arps_b": "b_arps",
}

#: Objective labels in physical units, in the order of ObjectiveFunctions.evaluate.
OBJECTIVES = ("PI (STB/d/psi)", "EUR (MMbbl)", "NPV (M$)", "SRV (MMft3)", "Skin", "Cost (M$)", "FDI", "Sand risk")
_SIGNS = np.array([-1.0, -10.0, -1.0, -1.0, 1.0, 1.0, 1.0, 1.0])

#: Surrogate targets and models.
TARGETS = ("PI_stb_day_psi", "S_total", "EUR_MMbbl", "NPV_MM")
MODELS = ("linear", "ensemble", "kriging")
MODEL_NAMES = {"mean": "Mean benchmark", "linear": "OLS linear model", "ensemble": "Random forest and boosting", "kriging": "Kriging (Gaussian process)"}
KRIGING_MAX_ROWS = 2000


def _check(name: str, value: float, low: float, high: float) -> float:
    value = float(value)
    if not (math.isfinite(value) and low <= value <= high):
        raise ValueError(f"{name} must lie between {low:g} and {high:g}, not {value:g}. Enter a value in that range.")
    return value


# ------------------------------------------------------------------------- skin
def perforation_skin(
    spf: float = WORKED_EXAMPLE["spf"],
    penetration_in: float = WORKED_EXAMPLE["penetration_in"],
    hole_diameter_in: float = WORKED_EXAMPLE["hole_diameter_in"],
    wellbore_radius_ft: float = WORKED_EXAMPLE["wellbore_radius_ft"],
    kh_md: float = WORKED_EXAMPLE["kh_md"],
    kv_md: float = WORKED_EXAMPLE["kv_md"],
    phasing_deg: float = WORKED_EXAMPLE["phasing_deg"],
) -> dict[str, float]:
    """Karakas and Tariq perforation skin and its three parts.

    The total is :math:`s_p = s_H + s_V + s_{wb}`, where:

    - :math:`s_H` is the plane-flow skin of the effective wellbore radius
    - :math:`s_V` is the vertical convergence skin between shots
    - :math:`s_{wb}` is the wellbore skin
    """
    _check("spf", spf, 0.1, 30)
    _check("penetration_in", penetration_in, 1, 60)
    _check("hole_diameter_in", hole_diameter_in, 0.1, 2)
    _check("wellbore_radius_ft", wellbore_radius_ft, 0.1, 1)
    _check("kh_md", kh_md, 0.001, 100000)
    _check("kv_md", kv_md, 0.0001, 100000)
    if float(phasing_deg) not in KT_PHASINGS:
        raise ValueError(f"phasing_deg must be one of {', '.join(f'{p:g}' for p in KT_PHASINGS)}, not {phasing_deg:g}. These angles have published coefficients.")
    from modules.simulator import SkinCalculator

    result = SkinCalculator().kt_skin(spf, penetration_in, hole_diameter_in, wellbore_radius_ft, kh_md, kv_md, phasing_deg)
    return {key: float(result[key]) for key in ("S_H", "S_V", "S_wb", "S_KT")}


# ----------------------------------------------------------------- simulation
def simulate_well(**inputs: float) -> dict[str, Any]:
    """Run the coupled simulator of the original for one well.

    ``inputs`` take the column names of the original generator, such as
    ``permeability_mD`` or ``spf``. Missing names take the defaults of
    ``config.py``. The result holds the scalar answers and the rate forecast.
    """
    from config import DEFAULT_ECON, DEFAULT_GEO, DEFAULT_PERF, DEFAULT_RES
    from modules.simulator import CoupledSimulator

    params = {**DEFAULT_RES, **DEFAULT_PERF, **DEFAULT_GEO, **DEFAULT_ECON, **inputs}
    out = CoupledSimulator().run_well(params)
    scalars = {key: (bool(v) if isinstance(v, (bool, np.bool_)) else float(v)) for key, v in out.items() if np.isscalar(v)}
    scalars["forecast"] = [[float(t), float(q)] for t, q in zip(out["t_arr"], out["q_arr"])]
    return scalars


# ------------------------------------------------------------------ optimiser
def reservoir_of(**values: float) -> dict[str, float]:
    """Check reservoir inputs and translate them to the names of the original."""
    unknown = set(values) - set(RESERVOIR)
    if unknown:
        raise ValueError(f"Unknown reservoir inputs {', '.join(sorted(unknown))}. Use the names {', '.join(RESERVOIR)}.")
    checked = {name: _check(name, values.get(name, default), low, high) for name, (default, low, high) in RESERVOIR.items()}
    original = {_ORIGINAL_KEYS[name]: value for name, value in checked.items()}
    original["k_vertical_mD"] = 0.1 * original["permeability_mD"]
    return original


def reservoir_from_json(text: str) -> dict[str, float]:
    """Reservoir inputs from JSON text with the names of ``RESERVOIR``. Empty text gives the defaults."""
    if not text.strip():
        return reservoir_of()
    try:
        values = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"reservoir is not valid JSON ({error.msg}). Pass an object such as {{\"permeability_md\": 150}}.") from None
    if not isinstance(values, dict):
        raise ValueError("reservoir must be a JSON object with names and numbers.")
    return reservoir_of(**values)


def bounds_from_json(text: str) -> list[tuple[float, float]]:
    """Design bounds from JSON text, as {"spf": [4, 20], ...}. Missing names keep the bounds of the original."""
    from config import OPT_BOUNDS

    bounds = [tuple(map(float, b)) for b in OPT_BOUNDS.values()]
    if not text.strip():
        return bounds
    try:
        given = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"bounds is not valid JSON ({error.msg}). Pass an object such as {{\"cluster_spacing_ft\": [20, 40]}}.") from None
    if not isinstance(given, dict) or set(given) - set(DESIGN):
        raise ValueError(f"bounds must be a JSON object with names from {', '.join(DESIGN)}.")
    for name, pair in given.items():
        i = DESIGN.index(name)
        if not (isinstance(pair, list) and len(pair) == 2):
            raise ValueError(f"bounds of {name} must be a list of two numbers, low and high.")
        low, high = float(pair[0]), float(pair[1])
        outer = OPT_BOUNDS[list(OPT_BOUNDS)[i]]
        if not (outer[0] <= low < high <= outer[1]):
            raise ValueError(f"bounds of {name} must satisfy {outer[0]:g} <= low < high <= {outer[1]:g}, not [{low:g}, {high:g}].")
        bounds[i] = (low, high)
    return bounds


def objectives_of(reservoir: dict[str, float]):
    """The objective and constraint functions of the original optimiser."""
    from modules.optimizer import ObjectiveFunctions

    return ObjectiveFunctions(reservoir)


@dataclass
class Evaluation:
    """One design with its objectives in physical units and its total constraint violation."""

    design: tuple[float, ...]
    values: tuple[float, ...]
    violation: float

    @property
    def feasible(self) -> bool:
        return self.violation <= 1e-9

    def row(self) -> dict[str, Any]:
        out = dict(zip(DESIGN, self.design))
        out.update(zip(OBJECTIVES, self.values))
        out["violation"] = self.violation
        out["feasible"] = self.feasible
        return out


def evaluate(obj, design) -> Evaluation:
    """Objectives and constraint violation of one design."""
    x = np.asarray(design, dtype=float)
    f = obj.evaluate(x)
    return Evaluation(tuple(float(v) for v in x), tuple(float(v) for v in f * _SIGNS), obj.total_violation(x))


def check_design(design, bounds=None) -> tuple[float, ...]:
    """Check one design against the bounds of the original optimiser."""
    from config import OPT_BOUNDS

    bounds = bounds or list(OPT_BOUNDS.values())
    if len(design) != len(DESIGN):
        raise ValueError(f"A design has {len(DESIGN)} numbers ({', '.join(DESIGN)}), not {len(design)}.")
    return tuple(_check(name, value, low, high) for name, value, (low, high) in zip(DESIGN, design, bounds))


def non_dominated(F: np.ndarray) -> np.ndarray:
    """Indices of the rows of ``F`` that no other row dominates, for minimisation."""
    keep = []
    for i in range(len(F)):
        better_or_equal = np.all(F <= F[i], axis=1)
        strictly = np.any(F < F[i], axis=1)
        if not np.any(better_or_equal & strictly):
            keep.append(i)
    return np.array(keep, dtype=int)


def joint_hypervolume(fronts: list[np.ndarray], samples: int = 40000, seed: int = 0) -> list[float]:
    """Monte Carlo hypervolumes of several fronts on one common scale.

    Objectives are minimised and scaled to the range of all fronts together,
    so the volumes compare directly. The reference point is 1.01 in all scaled
    objectives. An empty front has volume 0.
    """
    filled = [f for f in fronts if len(f)]
    if not filled:
        return [0.0] * len(fronts)
    stacked = np.vstack(filled)
    ideal = stacked.min(axis=0)
    span = np.maximum(stacked.max(axis=0) - ideal, 1e-12)
    ref = 1.01
    points = np.random.default_rng(seed).random((samples, stacked.shape[1])) * ref
    volumes = []
    for front in fronts:
        if not len(front):
            volumes.append(0.0)
            continue
        scaled = (front - ideal) / span
        dominated = np.zeros(samples, dtype=bool)
        for p in scaled:
            dominated |= np.all(p <= points, axis=1)
        volumes.append(float(dominated.mean() * ref ** stacked.shape[1]))
    return volumes


@dataclass
class Generation:
    number: int
    hypervolume: float
    feasible_fraction: float
    pareto_size: int


@dataclass
class Comparison:
    """One measure for NSGA-II, the random search and the reference completion."""

    name: str
    nsga: float
    random: float
    reference: float


@dataclass
class Outcome:
    pareto: list[Evaluation]
    comparisons: list[Comparison]
    evaluations: int


def random_search(obj, bounds, evaluations: int, seed: int) -> list[Evaluation]:
    """Uniform random designs within the bounds, the benchmark of the optimiser."""
    rng = np.random.default_rng(seed + 100003)
    low = np.array([b[0] for b in bounds])
    high = np.array([b[1] for b in bounds])
    return [evaluate(obj, low + rng.random(len(bounds)) * (high - low)) for _ in range(evaluations)]


def _compare(pareto: list[Evaluation], randoms: list[Evaluation], reference: Evaluation, seed: int) -> list[Comparison]:
    def feasible(items):
        return [e for e in items if e.feasible]

    nsga_ok, random_ok = feasible(pareto), feasible(randoms)

    def best(items, index, sign):
        values = [sign * e.values[index] for e in items]
        return sign * max(values) if values else float("nan")

    def minimised(items):
        # the raw minimisation objectives of the optimiser
        return np.array([np.array(e.values) / _SIGNS for e in items]).reshape(-1, len(OBJECTIVES))

    random_front = minimised(random_ok)
    if len(random_front):
        random_front = random_front[non_dominated(random_front)]
    hv_nsga, hv_random = joint_hypervolume([minimised(nsga_ok), random_front], seed=seed)
    ref_ok = reference.feasible
    rows = [
        Comparison("Feasible designs found", float(len(nsga_ok)), float(len(random_ok)), float(ref_ok)),
        Comparison("Best NPV (M$)", best(nsga_ok, 2, 1), best(random_ok, 2, 1), reference.values[2]),
        Comparison("Best PI (STB/d/psi)", best(nsga_ok, 0, 1), best(random_ok, 0, 1), reference.values[0]),
        Comparison("Lowest skin", best(nsga_ok, 4, -1), best(random_ok, 4, -1), reference.values[4]),
        Comparison("Lowest sand risk", best(nsga_ok, 7, -1), best(random_ok, 7, -1), reference.values[7]),
        Comparison("Joint hypervolume", hv_nsga, hv_random, float("nan")),
    ]
    return rows


def optimise(
    reservoir: dict[str, float],
    bounds: list[tuple[float, float]] | None = None,
    population: int = 80,
    generations: int = 60,
    seed: int = 42,
    constrained: bool = True,
    refine: bool = True,
    stop: threading.Event | None = None,
) -> Iterator[Generation | Outcome]:
    """Constrained NSGA-II over the seven design variables, with benchmarks.

    The generator yields one ``Generation`` per generation and a final
    ``Outcome`` with the Pareto designs and the comparison with a random
    search of the same number of evaluations and with the reference
    completion. Setting ``stop`` ends the search at the next generation.
    """
    from config import OPT_BOUNDS
    from modules.optimizer import NSGA2

    bounds = bounds or [tuple(map(float, b)) for b in OPT_BOUNDS.values()]
    obj = objectives_of(reservoir)
    opt = NSGA2(obj.evaluate, bounds, constraint_fn=obj.constraint_violation if constrained else None, pop_size=population, n_gen=generations, seed=seed)
    items: queue.Queue = queue.Queue()
    stop = stop or threading.Event()

    class Cancelled(Exception):
        pass

    def progress(_fraction: float) -> None:
        h = opt.history
        items.put(Generation(h["gen"][-1] + 1, h["hypervolume"][-1], h["feasible_fraction"][-1], h["pareto_size"][-1]))
        if stop.is_set():
            raise Cancelled

    def work() -> None:
        try:
            pop, F, idx = opt.run(progress_cb=progress)
            if refine:
                pop, F, idx = opt.refine(pop, F, idx, n_refine=8)
            items.put(("done", pop, F, idx))
        except Cancelled:
            items.put(("cancelled",))
        except BaseException as error:  # handed to the caller below
            items.put(("error", error))

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    while True:
        item = items.get()
        if isinstance(item, Generation):
            yield item
            continue
        thread.join()
        if item[0] == "error":
            raise item[1]
        if item[0] == "cancelled":
            return
        _, pop, F, idx = item
        break

    pareto = [evaluate(obj, pop[i]) for i in idx]
    pareto.sort(key=lambda e: (not e.feasible, -e.values[2]))
    budget = population * (generations + 1)
    randoms = random_search(obj, bounds, budget, seed)
    reference = evaluate(obj, REFERENCE_DESIGN)
    yield Outcome(pareto, _compare(pareto, randoms, reference, seed), budget)


# ------------------------------------------------------------------ surrogates
def synthetic_wells(n_wells: int = 500, seed: int = 1):
    """Synthetic wells from the generator of the original, run through the coupled simulator."""
    import warnings

    from modules.data_gen import NigerDeltaDataGenerator
    from modules.simulator import CoupledSimulator

    _check("n_wells", n_wells, 50, 5000)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return CoupledSimulator().run_dataset(NigerDeltaDataGenerator(int(n_wells), seed=int(seed)).generate())


def wells_from_csv(text: str):
    """A table of wells from CSV text with the feature columns and at least one target column."""
    import pandas as pd

    from modules.ml_engine import FEATURE_COLS

    try:
        df = pd.read_csv(io.StringIO(text))
    except Exception as error:  # pandas raises several types
        raise ValueError(f"The table cannot be read as CSV ({error}). Upload a comma-separated file with a header row.") from None
    missing = [c for c in FEATURE_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"The table has no column {', '.join(missing)}. It needs {', '.join(FEATURE_COLS)} and a target.")
    if len(df) < 50:
        raise ValueError(f"The table has {len(df)} rows. Provide at least 50 wells.")
    return df


@dataclass
class Score:
    model: str
    r2: float
    rmse: float
    mae: float
    seconds: float


def train_surrogates(df, target: str = "PI_stb_day_psi", models=MODELS, test_fraction: float = 0.2, seed: int = 1) -> Iterator[Score]:
    """Fit surrogate regressors on part of the wells and score them on the held-out rest.

    The held-out wells take no part in fitting, scaling or early stopping. The
    mean of the fitted wells is the simplest benchmark, and the OLS model of
    the original is the linear one.
    """
    import warnings

    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
    from sklearn.model_selection import train_test_split

    from modules.ml_engine import FEATURE_COLS, EnsembleModel, KrigingModel, LinearBaselineModel

    if target not in TARGETS:
        raise ValueError(f"target must be one of {', '.join(TARGETS)}, not {target!r}.")
    if target not in df.columns:
        raise ValueError(f"The table has no column {target}. Add it or choose another target.")
    unknown = [m for m in models if m not in MODELS]
    if unknown or not models:
        raise ValueError(f"models must be a selection of {', '.join(MODELS)}, not {', '.join(unknown) or 'nothing'}.")
    _check("test_fraction", test_fraction, 0.05, 0.5)
    data = df[list(FEATURE_COLS) + [target]].apply(lambda c: c.astype(float)).dropna()
    if len(data) < 50:
        raise ValueError(f"Only {len(data)} wells have all the columns filled. Provide at least 50 complete rows.")
    X, y = data[list(FEATURE_COLS)].to_numpy(), data[target].to_numpy()
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=test_fraction, random_state=int(seed))
    if "kriging" in models and len(Xtr) > KRIGING_MAX_ROWS:
        raise ValueError(f"Kriging fits at most {KRIGING_MAX_ROWS} wells, and this split has {len(Xtr)}. Use fewer wells or leave Kriging out.")

    def score(name: str, predicted: np.ndarray, seconds: float) -> Score:
        return Score(name, float(r2_score(yte, predicted)), float(np.sqrt(mean_squared_error(yte, predicted))), float(mean_absolute_error(yte, predicted)), seconds)

    yield score("mean", np.full_like(yte, ytr.mean()), 0.0)
    for name in models:
        start = time.perf_counter()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if name == "linear":
                model = LinearBaselineModel().fit(Xtr, ytr, feat_names=list(FEATURE_COLS))
            elif name == "ensemble":
                model = EnsembleModel(random_state=int(seed)).fit(Xtr, ytr, feat_names=list(FEATURE_COLS))
            else:
                model = KrigingModel(random_state=int(seed)).fit(Xtr, ytr)
            predicted = np.asarray(model.predict(Xte), dtype=float)
        yield score(name, predicted, time.perf_counter() - start)
