"""Perforation Optimizer as a PERD workflow.

The operations serve the method of PerfoSim Pro v3 by warexxoft-alt. The
method itself lives in ``perforation_optimizer.py`` and in the original
``modules/`` folder. Importing this file trains nothing and reads no data.

- ``skin`` computes the Karakas and Tariq perforation skin of one design.
- ``simulate`` runs the coupled single-well simulation.
- ``optimize`` runs the constrained NSGA-II search and its benchmarks.
- ``surrogates`` trains surrogate regressors on simulated wells and scores them on held-out wells.
- ``evaluate_designs`` scores a stream of designs one by one.
- ``rank_designs`` ranks a stream of designs and returns a CSV table.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import threading
from typing import Any, AsyncIterator, Callable, Iterator

from perd_worker import WorkflowData, WorkflowStreamInput, WorkflowStreamOutput, workflow

import perforation_optimizer as po
from user_files import table_of

DEFAULTS = {name: default for name, (default, _, _) in po.RESERVOIR.items()}


async def _from_thread(make: Callable[[threading.Event], Iterator[Any]]) -> AsyncIterator[Any]:
    """Run a blocking iterator in a thread, so the worker stays responsive.

    The iterator receives an event that the caller sets on cancellation.
    """
    loop = asyncio.get_running_loop()
    items: asyncio.Queue[Any] = asyncio.Queue()
    cancelled = threading.Event()
    finished = object()

    def work() -> None:
        try:
            for item in make(cancelled):
                if cancelled.is_set():
                    return
                loop.call_soon_threadsafe(items.put_nowait, item)
        finally:
            if not cancelled.is_set():
                loop.call_soon_threadsafe(items.put_nowait, finished)

    task = asyncio.ensure_future(asyncio.to_thread(work))
    try:
        while (item := await items.get()) is not finished:
            yield item
        await task  # raises the error of the thread, if any
    finally:
        cancelled.set()


@workflow.unary
def skin(
    spf: float = 2.0,
    penetration_in: float = 8.0,
    hole_diameter_in: float = 0.5,
    wellbore_radius_ft: float = 0.328,
    kh_md: float = 100.0,
    kv_md: float = 10.0,
    phasing_deg: float = 180.0,
) -> str:
    """Karakas and Tariq perforation skin of one design, as JSON text.

    The defaults are the worked example of SPE Monograph 16, and the answer
    then carries the published values under ``published``. ``phasing_deg``
    takes 0, 45, 60, 90, 120 or 180.
    """
    result: dict[str, Any] = po.perforation_skin(spf, penetration_in, hole_diameter_in, wellbore_radius_ft, kh_md, kv_md, phasing_deg)
    given = dict(spf=spf, penetration_in=penetration_in, hole_diameter_in=hole_diameter_in, wellbore_radius_ft=wellbore_radius_ft, kh_md=kh_md, kv_md=kv_md, phasing_deg=phasing_deg)
    if all(abs(float(given[k]) - v) < 1e-9 for k, v in po.WORKED_EXAMPLE.items()):
        result["published"] = po.PUBLISHED_SKIN
    return json.dumps(result)


@workflow.unary
def simulate(
    permeability_md: float = 150.0,
    net_pay_ft: float = 25.0,
    porosity: float = 0.22,
    viscosity_cp: float = 2.5,
    oil_fvf: float = 1.25,
    reservoir_pressure_psi: float = 3500.0,
    damage_skin: float = 4.0,
    spf: float = 12.0,
    phasing_deg: float = 60.0,
    penetration_in: float = 18.0,
    hole_diameter_in: float = 0.45,
    underbalance_psi: float = -500.0,
    cluster_spacing_ft: float = 30.0,
    n_clusters: float = 4.0,
    n_stages: float = 20.0,
) -> str:
    """Coupled simulation of one well, as JSON text.

    The answer holds skin parts, productivity index, initial rate, EUR, NPV,
    sand risk and a 20-year rate forecast under ``forecast`` as pairs of
    years and STB/day. Other inputs take the defaults of ``config.py``.
    """
    values = {
        "permeability_mD": po._check("permeability_md", permeability_md, 0.1, 10000),
        "k_vertical_mD": 0.1 * permeability_md,
        "net_pay_ft": po._check("net_pay_ft", net_pay_ft, 1, 500),
        "porosity": po._check("porosity", porosity, 0.01, 0.45),
        "oil_viscosity_cp": po._check("viscosity_cp", viscosity_cp, 0.1, 1000),
        "oil_fvf": po._check("oil_fvf", oil_fvf, 1, 3),
        "initial_pressure_psi": po._check("reservoir_pressure_psi", reservoir_pressure_psi, 500, 20000),
        "pore_pressure_psi": 0.95 * reservoir_pressure_psi,
        "damage_skin": po._check("damage_skin", damage_skin, 0, 50),
        "spf": po._check("spf", spf, 1, 30),
        "phasing": po._check("phasing_deg", phasing_deg, 0, 180),
        "pen_depth_in": po._check("penetration_in", penetration_in, 1, 60),
        "hole_dia_in": po._check("hole_diameter_in", hole_diameter_in, 0.1, 2),
        "underbalance_psi": po._check("underbalance_psi", underbalance_psi, -5000, 2000),
        "cluster_spacing_ft": po._check("cluster_spacing_ft", cluster_spacing_ft, 1, 500),
        "n_clusters": po._check("n_clusters", n_clusters, 1, 50),
        "n_stages": po._check("n_stages", n_stages, 1, 200),
    }
    return json.dumps(po.simulate_well(**values))


@workflow.output_stream
async def optimize(
    permeability_md: float = DEFAULTS["permeability_md"],
    net_pay_ft: float = DEFAULTS["net_pay_ft"],
    viscosity_cp: float = DEFAULTS["viscosity_cp"],
    oil_fvf: float = DEFAULTS["oil_fvf"],
    drainage_radius_ft: float = DEFAULTS["drainage_radius_ft"],
    wellbore_radius_ft: float = DEFAULTS["wellbore_radius_ft"],
    reservoir_pressure_psi: float = DEFAULTS["reservoir_pressure_psi"],
    damage_skin: float = DEFAULTS["damage_skin"],
    min_horizontal_stress_psi: float = DEFAULTS["min_horizontal_stress_psi"],
    ucs_mpa: float = DEFAULTS["ucs_mpa"],
    decline_per_year: float = DEFAULTS["decline_per_year"],
    arps_b: float = DEFAULTS["arps_b"],
    bounds: str = "",
    population: int = 80,
    generations: int = 60,
    seed: int = 42,
    constrained: bool = True,
    refine: bool = True,
) -> WorkflowStreamOutput[str, int, float, float, float, float, float, float, str]:
    """Search perforation and cluster designs with constrained NSGA-II.

    The eight objectives are the productivity index, EUR, NPV and stimulated
    volume (maximised) and the skin, cost, fluid divergence index and sand
    risk (minimised). ``bounds`` is optional JSON text that narrows the design
    ranges, as ``{"cluster_spacing_ft": [20, 40]}``. A random search with the
    same number of evaluations and the reference completion (12 shots per ft,
    120 degrees, 18 in, 0.45 in, -500 psi, 30 ft, 5 clusters) are the
    benchmarks.

    The answers are rows of nine fields, and field 0 names their kind.

    - ``("generation", number, hypervolume, feasible fraction, front size, 0, 0, 0, "")``
    - ``("design", rank, NPV, PI, EUR, skin, sand risk, cost, JSON of the full design)``
    - ``("benchmark", row, NSGA-II, random search, reference, evaluations, 0, 0, measure)``
    """
    reservoir = po.reservoir_of(
        permeability_md=permeability_md, net_pay_ft=net_pay_ft, viscosity_cp=viscosity_cp, oil_fvf=oil_fvf,
        drainage_radius_ft=drainage_radius_ft, wellbore_radius_ft=wellbore_radius_ft,
        reservoir_pressure_psi=reservoir_pressure_psi, damage_skin=damage_skin,
        min_horizontal_stress_psi=min_horizontal_stress_psi, ucs_mpa=ucs_mpa,
        decline_per_year=decline_per_year, arps_b=arps_b,
    )
    design_bounds = po.bounds_from_json(bounds)
    po._check("population", population, 8, 400)
    if population % 2:
        raise ValueError(f"population must be an even number, not {population}. NSGA-II breeds children in pairs.")
    po._check("generations", generations, 1, 500)
    po._check("seed", seed, 0, 2**31 - 1)

    def rows(stop: threading.Event) -> Iterator[tuple]:
        for item in po.optimise(reservoir, design_bounds, int(population), int(generations), int(seed), constrained, refine, stop):
            if isinstance(item, po.Generation):
                yield "generation", item.number, item.hypervolume, item.feasible_fraction, float(item.pareto_size), 0.0, 0.0, 0.0, ""
                continue
            for rank, e in enumerate(item.pareto, 1):
                v = e.values
                yield "design", rank, v[2], v[0], v[1], v[4], v[7], v[5], json.dumps(e.row())
            for n, c in enumerate(item.comparisons, 1):
                yield "benchmark", n, c.nsga, c.random, c.reference, float(item.evaluations), 0.0, 0.0, c.name

    async for row in _from_thread(rows):
        yield row


@workflow.output_stream
async def surrogates(
    table: str = "",
    n_wells: int = 500,
    data_seed: int = 1,
    target: str = "PI_stb_day_psi",
    models: str = "linear,ensemble,kriging",
    test_fraction: float = 0.2,
    seed: int = 1,
    data: WorkflowData = None,
) -> WorkflowStreamOutput[str, int, float, float, float, float, str]:
    """Train surrogate regressors on wells and score them on held-out wells.

    ``table`` is CSV text with the columns spf, phasing, pen_depth_in,
    hole_dia_in, permeability_mD, net_pay_ft, initial_pressure_psi and
    oil_viscosity_cp and the target column. Empty, it stands for ``n_wells``
    synthetic wells from the generator and simulator of the original, drawn
    with ``data_seed``. ``target`` is PI_stb_day_psi, S_total, EUR_MMbbl or
    NPV_MM. ``models`` is a comma-separated choice of linear, ensemble and
    kriging. The mean of the fitted wells is always scored as the benchmark.

    The answers are ``("data", wells, held-out wells, target mean, target spread, 0, target)``
    first and then ``("score", rank, R2, RMSE, MAE, seconds, model)``, one per model.

    ``data`` is a file with the same columns from PERD's file manager and takes the place of ``table``.
    """
    table = await asyncio.to_thread(table_of, table, data)
    chosen = tuple(m.strip() for m in models.split(",") if m.strip())
    if not chosen or set(chosen) - set(po.MODELS):
        raise ValueError(f"models must be a comma-separated choice of {', '.join(po.MODELS)}, not {models!r}.")
    if target not in po.TARGETS:
        raise ValueError(f"target must be one of {', '.join(po.TARGETS)}, not {target!r}.")
    po._check("test_fraction", test_fraction, 0.05, 0.5)
    po._check("seed", seed, 0, 2**31 - 1)
    po._check("data_seed", data_seed, 0, 2**31 - 1)
    if not table.strip():
        po._check("n_wells", n_wells, 50, 5000)

    def rows(stop: threading.Event) -> Iterator[tuple]:
        df = po.wells_from_csv(table) if table.strip() else po.synthetic_wells(int(n_wells), int(data_seed))
        if target not in df.columns:
            raise ValueError(f"The table has no column {target}. Add it or choose another target.")
        y = df[target].astype(float)
        yield "data", len(df), float(round(len(df) * test_fraction)), float(y.mean()), float(y.std()), 0.0, target
        for rank, s in enumerate(po.train_surrogates(df, target, chosen, test_fraction, int(seed))):
            yield "score", rank, s.r2, s.rmse, s.mae, s.seconds, po.MODEL_NAMES[s.model]

    async for row in _from_thread(rows):
        yield row


DesignStream = WorkflowStreamInput[float, float, float, float, float, float, float]


async def _evaluations(designs: AsyncIterator[tuple], reservoir: str) -> AsyncIterator[po.Evaluation]:
    obj = await asyncio.to_thread(po.objectives_of, po.reservoir_from_json(reservoir))
    async for design in designs:
        yield await asyncio.to_thread(po.evaluate, obj, po.check_design(tuple(design)))


@workflow.bi_di
async def evaluate_designs(
    designs: DesignStream,
    reservoir: str = "",
) -> WorkflowStreamOutput[int, bool, float, float, float, float, float, float, float]:
    """Score a stream of designs, one answer per design.

    A design is (shots per ft, phasing in degrees, penetration in in, hole
    diameter in in, underbalance in psi, cluster spacing in ft, clusters),
    within the bounds of ``optimize``. ``reservoir`` is JSON text with the
    reservoir inputs of ``optimize``, and empty text takes their defaults.
    The answers are (index, feasible, NPV, PI, EUR, skin, sand risk, cost,
    constraint violation).
    """
    index = 0
    async for e in _evaluations(designs, reservoir):
        index += 1
        v = e.values
        yield index, e.feasible, v[2], v[0], v[1], v[4], v[7], v[5], e.violation


@workflow.input_stream
async def rank_designs(designs: DesignStream, reservoir: str = "") -> str:
    """Rank a stream of designs by NPV, feasible designs first, as CSV text.

    The designs and ``reservoir`` are those of ``evaluate_designs``.
    """
    rows = [e.row() async for e in _evaluations(designs, reservoir)]
    if not rows:
        raise ValueError("No designs arrived. Send at least one design of seven numbers.")
    rows.sort(key=lambda r: (not r["feasible"], -r["NPV (M$)"]))
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=["rank", *rows[0]])
    writer.writeheader()
    for rank, row in enumerate(rows, 1):
        writer.writerow({"rank": rank, **row})
    return out.getvalue()
