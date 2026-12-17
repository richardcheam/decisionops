# Results

Frozen outputs of evaluation runs, one folder per area. Reports and the generated pages (`docs/evaluation.md`, the
README numbers) read these files; nothing here is edited by hand. Each run keeps the name it had when it was
written (`m<milestone>-<what>`), so a milestone is easy to find in `docs/plan/archive/`.

| Folder | What is in it |
|---|---|
| `intake/` | Customer intake extraction, held-out run |
| `evidence/` | Carrier and customer photo evidence readings (development and held-out) |
| `routing/` | The Copilot intent router: rules, hybrid, the independent set |
| `copilot/` | Copilot model comparison, held-out run, labelling files, the staff assistant runs |
| `resolution/` | Resolution options, draft review, shadow runs, the end-state evaluation |
| `cascade/` | The judgement cascade selection and its challenge set |
| `judgement/` | The judgement benchmark, the bake-off and the jury |
| `retrieval/` | Policy retrieval and the reranker |
| `scale/` | Vector search at 100,000 and 1,000,000 vectors, and memory of the production stack |
| `live-gates/` | Live Bedrock story gates, with cost and timing, and the specialist coverage runs |

Two files hold names from before the folders existed: `judgement/m7b-jury-selection.json` and the manifest
`data/policies/v2/titan-retest.json` record their inputs under `results/<name>`. The code that checks them maps those
names to the folders, so the frozen files stay as they were written.
