"""Tests of the method in perforation_optimizer.py."""

import json

import numpy as np
import pytest

import perforation_optimizer as po


def test_the_skin_reproduces_the_published_worked_example():
    result = po.perforation_skin()
    for key, published in po.PUBLISHED_SKIN.items():
        assert result[key] == pytest.approx(published, abs=0.05)
    assert result["S_KT"] == pytest.approx(result["S_H"] + result["S_V"] + result["S_wb"])


def test_zero_phasing_uses_a_quarter_of_the_penetration():
    # Karakas and Tariq give rw' = Lp / 4 at 0 degrees, so s_H = ln(rw / (Lp / 4)).
    result = po.perforation_skin(penetration_in=12.0, wellbore_radius_ft=0.354, phasing_deg=0.0)
    assert result["S_H"] == pytest.approx(np.log(0.354 / 0.25))


def test_the_skin_refuses_a_phasing_without_coefficients():
    with pytest.raises(ValueError, match="phasing_deg"):
        po.perforation_skin(phasing_deg=135.0)


def test_more_shots_lower_the_vertical_skin():
    low = po.perforation_skin(spf=1.0)["S_V"]
    high = po.perforation_skin(spf=4.0)["S_V"]
    assert high < low


def test_the_simulation_returns_scalars_and_a_forecast():
    out = po.simulate_well()
    assert out["PI_stb_day_psi"] > 0 and out["EUR_MMbbl"] > 0
    assert len(out["forecast"]) == 201 and out["forecast"][0][1] == pytest.approx(out["q_initial_stbd"])
    json.dumps(out)


def test_reservoir_inputs_are_checked():
    with pytest.raises(ValueError, match="permeability_md"):
        po.reservoir_of(permeability_md=-1.0)
    with pytest.raises(ValueError, match="Unknown"):
        po.reservoir_of(porosity=0.2)
    with pytest.raises(ValueError, match="drainage_radius_ft"):
        po.reservoir_of(drainage_radius_ft=50.0)
    assert po.reservoir_from_json("") == po.reservoir_of()
    assert po.reservoir_from_json('{"net_pay_ft": 40}')["net_pay_ft"] == 40.0


def test_bounds_narrow_the_defaults_only():
    bounds = po.bounds_from_json('{"cluster_spacing_ft": [20, 40]}')
    assert bounds[5] == (20.0, 40.0) and bounds[0] == (4.0, 20.0)
    with pytest.raises(ValueError, match="cluster_spacing_ft"):
        po.bounds_from_json('{"cluster_spacing_ft": [5, 40]}')
    with pytest.raises(ValueError, match="not valid JSON"):
        po.bounds_from_json("{")


def test_evaluation_decodes_the_objectives_in_physical_units():
    obj = po.objectives_of(po.reservoir_of())
    e = po.evaluate(obj, po.REFERENCE_DESIGN)
    x = np.array(po.REFERENCE_DESIGN)
    assert e.values[0] == pytest.approx(obj.PI(x))
    assert e.values[1] == pytest.approx(obj.EUR(x) / 1e6)
    assert e.values[2] == pytest.approx(obj.NPV(x) / 1e6)
    # with the default reservoir the reference design breaks the sand-control constraint
    assert not e.feasible and e.values[7] > 1.0


def test_non_dominated_and_joint_hypervolume():
    F = np.array([[0.0, 1.0], [1.0, 0.0], [1.0, 1.0], [0.5, 0.5]])
    assert sorted(po.non_dominated(F).tolist()) == [0, 1, 3]
    better, worse = po.joint_hypervolume([F[[0, 1, 3]], F[[2]]], samples=20000)
    assert better > worse >= 0.0
    assert po.joint_hypervolume([np.empty((0, 2))]) == [0.0]


def test_a_small_search_streams_generations_and_beats_the_reference():
    items = list(po.optimise(po.reservoir_of(), population=20, generations=5, seed=3, refine=False))
    gens = [i for i in items if isinstance(i, po.Generation)]
    assert [g.number for g in gens] == [1, 2, 3, 4, 5]
    outcome = items[-1]
    assert isinstance(outcome, po.Outcome) and outcome.evaluations == 120
    rows = {c.name: c for c in outcome.comparisons}
    assert rows["Best NPV (M$)"].nsga > rows["Best NPV (M$)"].reference
    assert all(e.feasible for e in outcome.pareto[: int(rows["Feasible designs found"].nsga)])


def test_the_search_repeats_itself_for_one_seed():
    def run():
        return [e.values for e in list(po.optimise(po.reservoir_of(), population=12, generations=3, seed=5, refine=False))[-1].pareto]

    assert run() == run()


def test_surrogates_score_held_out_wells_against_the_mean():
    df = po.synthetic_wells(120, seed=4)
    scores = {s.model: s for s in po.train_surrogates(df, "PI_stb_day_psi", ("linear", "kriging"), 0.25, seed=4)}
    assert set(scores) == {"mean", "linear", "kriging"}
    assert scores["mean"].r2 <= 0.0
    assert scores["kriging"].rmse < scores["mean"].rmse


def test_surrogate_arguments_are_checked():
    df = po.synthetic_wells(60, seed=1)
    with pytest.raises(ValueError, match="target"):
        list(po.train_surrogates(df, "porosity"))
    with pytest.raises(ValueError, match="models"):
        list(po.train_surrogates(df, models=("svm",)))
    with pytest.raises(ValueError, match="no column"):
        po.wells_from_csv("a,b\n1,2\n")
