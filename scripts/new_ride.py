"""Start a new sample ride file:  python3 scripts/new_ride.py "Dock fills while riding" G2 G7

Writes tests/rides/rides/R<next>-<name>.yaml with the skeleton filled in. Edit it, then run
python3 -m pytest tests/rides -k R<next>   (see tests/rides/README.md for every option).
"""

import re
import sys
from pathlib import Path

RIDES = Path(__file__).resolve().parent.parent / "tests" / "rides" / "rides"

if len(sys.argv) < 2:
    sys.exit(__doc__)
name, covers = sys.argv[1], sys.argv[2:]
nums = [int(m.group(1)) for p in RIDES.glob("R*.yaml") if (m := re.match(r"R(\d+)", p.stem))]
n = max(nums, default=0) + 1
slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
path = RIDES / f"R{n:02d}-{slug}.yaml"
path.write_text(f"""name: {name}
covers: [{", ".join(covers) or "X0"}]          # IDs from docs/ride-test-roadmap.md
story: >
  What happens, in plain words. If this ride shows a bug, add `known_issue:` until it's fixed.

feed:                   # minute -> changes, e.g.  3: {{E1: [20, 0]}}
chances:                # minute -> % chance of room, e.g.  3: {{E1: 0}}

steps:
  - plan: {{from: home, to: work}}
    expect: {{status: 200}}
  - walk_to_bike:
  - ride:
    expect: {{arrived_at: E1}}
""")
print(f"Wrote {path.relative_to(RIDES.parents[2])}")
