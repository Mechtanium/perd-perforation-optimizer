"""Evidence for the README, run from the root of the repository as python docs/evidence.py.

It prints the reproduction of the published skin example, NSGA-II against a random search over three seeds, and the held-out scores of the surrogates over three data seeds.
"""

import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import perforation_optimizer as po  # noqa: E402

print("Skin example", {k: round(v, 3) for k, v in po.perforation_skin().items()}, "published", po.PUBLISHED_SKIN)

for seed in (1, 2, 3):
    start = time.perf_counter()
    outcome = list(po.optimise(po.reservoir_of(), seed=seed))[-1]
    took = time.perf_counter() - start
    print(f"NSGA-II seed {seed}, {took:.1f} s, {outcome.evaluations} evaluations")
    for c in outcome.comparisons:
        print(f"  {c.name:28s} nsga {c.nsga:9.3f}  random {c.random:9.3f}  reference {c.reference:9.3f}")
print(f"Peak memory after the searches {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")

for target in ("PI_stb_day_psi", "NPV_MM"):
    for data_seed in (1, 2, 3):
        df = po.synthetic_wells(500, data_seed)
        scores = list(po.train_surrogates(df, target, po.MODELS, 0.2, data_seed))
        print(f"{target} data seed {data_seed}: " + " | ".join(f"{s.model} R2 {s.r2:.3f} RMSE {s.rmse:.3f} ({s.seconds:.1f} s)" for s in scores))
print(f"Peak memory at the end {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")
