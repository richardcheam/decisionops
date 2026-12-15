| Container | Peak working set (MiB) | In phase | Kernel peak incl. cache (MiB) | Limit (MiB) |
|---|---:|---|---:|---:|
| agent-mcp | 105 | end | 107 | 256 |
| api | 230 | burst | 233 | 384 |
| database | 203 | burst | 266 | 512 |
| frontend | 23 | unloaded | 24 | 128 |
| reranker | 508 | unloaded | 565 | 640 |
| showcase-api | 429 | burst | 448 | 768 |
| showcase-investigator | 90 | unloaded | 98 | 256 |
| showcase-worker | 82 | unloaded | 90 | 192 |
| staff-investigator | 128 | reranker | 137 | 256 |
| webhook-worker | 42 | end | 44 | 128 |
| **sum of the peaks** | **1840** | | | |
| **highest total at one instant** | **1818** | burst | | |
