---
name: Bug in a ride
about: Something went wrong planning or during a ride
labels: bug
---

**What happened** (where you were going, what the screen said):

**What should have happened:**

**When** (date and time, so the feed can be checked):

**Catalog event** (docs/ride-test-roadmap.md, e.g. G7), if you know it:

Fixing it: first write a sample ride that shows the bug (`python3 scripts/new_ride.py "..."`, add
`known_issue:`), then fix the app and delete the `known_issue:` line.
