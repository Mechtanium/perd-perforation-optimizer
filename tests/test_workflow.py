"""Tests of the operations in workflow.py and of the page."""

import asyncio
import csv
import io
import json

import pytest
from perd_worker.compiler import compile_contract

import perforation_optimizer as po
import workflow


def collect(stream):
    async def run():
        return [item async for item in stream]

    return asyncio.run(run())


async def feed(items):
    for item in items:
        yield item


def test_the_operations_compile_as_on_perd():
    assert compile_contract("perforation_optimizer", workflow.workflow) is not None
    assert sorted(workflow.workflow.ops) == ["evaluate_designs", "optimize", "rank_designs", "simulate", "skin", "surrogates"]


def test_skin_reports_the_published_example_by_default():
    answer = json.loads(workflow.skin())
    assert answer["S_KT"] == pytest.approx(4.0, abs=0.05)
    assert answer["published"] == po.PUBLISHED_SKIN
    assert "published" not in json.loads(workflow.skin(spf=4.0))


def test_simulate_returns_json_with_a_forecast():
    answer = json.loads(workflow.simulate(spf=16.0))
    assert answer["NPV_MM"] > 0 and len(answer["forecast"]) == 201


def test_optimize_streams_typed_rows_of_three_kinds():
    rows = collect(workflow.optimize(population=16, generations=4, seed=2, refine=False))
    types = workflow.workflow.ops["optimize"].output_item_types
    assert all(tuple(type(v) for v in row) == types for row in rows)
    kinds = [row[0] for row in rows]
    assert kinds[:4] == ["generation"] * 4 and kinds.count("benchmark") == 6
    designs = [row for row in rows if row[0] == "design"]
    assert designs and [row[1] for row in designs] == list(range(1, len(designs) + 1))
    first = json.loads(designs[0][8])
    assert set(po.DESIGN) <= set(first) and first["NPV (M$)"] == pytest.approx(designs[0][2])
    bench = {row[8]: row for row in rows if row[0] == "benchmark"}
    assert bench["Best NPV (M$)"][5] == 16 * 5


def test_optimize_narrows_the_bounds():
    rows = collect(workflow.optimize(bounds='{"cluster_spacing_ft": [20, 25]}', population=10, generations=2, refine=False))
    for row in rows:
        if row[0] == "design":
            assert 20 <= json.loads(row[8])["cluster_spacing_ft"] <= 25


def test_surrogates_stream_the_data_and_the_scores():
    rows = collect(workflow.surrogates(n_wells=80, models="linear", seed=3))
    types = workflow.workflow.ops["surrogates"].output_item_types
    assert all(tuple(type(v) for v in row) == types for row in rows)
    assert rows[0][0] == "data" and rows[0][1] == 80 and rows[0][2] == 16
    assert [row[6] for row in rows[1:]] == [po.MODEL_NAMES["mean"], po.MODEL_NAMES["linear"]]


def test_surrogates_accept_an_uploaded_table():
    df = po.synthetic_wells(70, seed=2)
    rows = collect(workflow.surrogates(table=df.to_csv(index=False), models="linear", target="NPV_MM"))
    assert rows[0][1] == 70 and rows[0][6] == "NPV_MM"


def test_evaluate_designs_answers_each_design():
    designs = [po.REFERENCE_DESIGN, (16.0, 60.0, 24.0, 0.6, -1000.0, 30.0, 4.0)]
    rows = collect(workflow.evaluate_designs(feed(designs), reservoir='{"net_pay_ft": 30}'))
    types = workflow.workflow.ops["evaluate_designs"].output_item_types
    assert [row[0] for row in rows] == [1, 2]
    assert all(tuple(type(v) for v in row) == types for row in rows)
    assert rows[0][1] is False


def test_rank_designs_returns_csv_with_feasible_designs_first():
    designs = [po.REFERENCE_DESIGN, (16.0, 60.0, 24.0, 0.6, -1000.0, 30.0, 4.0), (20.0, 90.0, 30.0, 0.75, -1400.0, 40.0, 3.0)]
    text = asyncio.run(workflow.rank_designs(feed(designs)))
    table = list(csv.DictReader(io.StringIO(text)))
    assert [row["rank"] for row in table] == ["1", "2", "3"]
    flags = [row["feasible"] == "True" for row in table]
    assert flags == sorted(flags, reverse=True)


@pytest.mark.parametrize(
    "call, message",
    [
        (lambda: workflow.skin(phasing_deg=135.0), "phasing_deg"),
        (lambda: workflow.skin(spf=float("nan")), "spf"),
        (lambda: workflow.simulate(porosity=0.9), "porosity"),
    ],
)
def test_bad_unary_arguments_are_refused(call, message):
    with pytest.raises(ValueError, match=message):
        call()


@pytest.mark.parametrize(
    "call, message",
    [
        (lambda: workflow.optimize(population=11), "even"),
        (lambda: workflow.optimize(generations=0), "generations"),
        (lambda: workflow.optimize(ucs_mpa=0.0), "ucs_mpa"),
        (lambda: workflow.optimize(bounds="[1]"), "bounds"),
        (lambda: workflow.surrogates(models="svm"), "models"),
        (lambda: workflow.surrogates(target="porosity"), "target"),
        (lambda: workflow.surrogates(table="a,b\n1,2"), "no column"),
        (lambda: workflow.evaluate_designs(feed([(1.0, 2.0)])), "7 numbers"),
        (lambda: workflow.evaluate_designs(feed([(40.0, 60.0, 24.0, 0.6, -1000.0, 30.0, 4.0)])), "spf"),
    ],
)
def test_bad_stream_arguments_are_refused(call, message):
    with pytest.raises(ValueError, match=message):
        collect(call())


def test_importing_the_workflow_loads_no_heavy_package():
    import subprocess
    import sys

    code = "import sys, workflow; print(any(m in sys.modules for m in ('sklearn', 'pandas', 'scipy', 'statsmodels')))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]))
    assert out.stdout.strip() == "False", out.stderr
