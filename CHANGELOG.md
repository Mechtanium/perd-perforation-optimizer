# Changelog

## 0.2.0

- The page takes the user's data from PERD's file manager with **Own wells**, as JSON lists of records, in place of a CSV upload. `tools/to_json.py` makes such a file from CSV.
- `surrogates` accepts the file as the new optional parameter `data` and reads it from the file manager. Earlier parameters and all answers are unchanged.
- The workflow is built with perd-worker 0.10, so its worker and its page have read-only files, `/tmp` in memory and 50 MiB of scratch disk each.

## 0.1.0

- First version as a PERD workflow, built on PerfoSim Pro v3 (version 3.1.0) by warexxoft-alt and released under GPL-2.0 like the original.
- Six operations serve the perforation skin, the single-well simulation, the NSGA-II search, the surrogate models and the scoring and ranking of given designs.
- A random search with the same number of evaluations and a reference completion stand beside the NSGA-II results.
- The surrogate models are scored on held-out synthetic wells beside a mean benchmark and a linear model.
- The Karakas and Tariq skin at 0 degree phasing uses a quarter of the penetration as the effective wellbore radius, as in the published model.
- The Streamlit app, the file readers, the hydraulic fracture design, the PINN and the report export of the original stay in the repository but are not part of the workflow.
