# Feature ideas and their PRD prompts

Ideas to make Tandem nicer to use, written 2026-12-04 after v5 (bike % at pick-up, room % at drop-off,
"just walk") shipped. Each has a ready-to-paste prompt: paste it into a new Claude Code session in this
repo and it will interview you one question at a time, then write `docs/prd-<feature>.md`. It writes no code.

Ordered by value for effort, best first.

---

## 1. "Was it there?" check-in at the dock

When the rider reaches the pick-up or drop-off dock, ask one tap: was there a bike / was there room?
Every answer is a real-world check of the %, which the model repo can use to measure calibration
on actual trips (today it only scores against the feed).

> I want to add a feature to this app: when the rider reaches their pick-up dock or drop-off dock during navigation, show a one-tap check-in asking "Was there a bike?" or "Was there room?", with Yes / No / Skip. Each answer is saved with the % the app showed, the dock and the time, so the model team can compare what we said with what really happened. Interview me with questions, one at a time, and then write a PRD in `docs/prd-dock-check-in.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 2. Coloured % pins on the map

Show the start, backup and drop-off candidates on the map as pins coloured by their % (green / amber /
red, with the number on the pin), so the rider sees the choice spatially, not only in the list.

> I want to add a feature to this app: on the trip map, show every candidate pick-up and drop-off dock as a pin labelled with its % chance (bike at pick-up, room at drop-off), coloured green, amber or red like the list. Tapping a pin selects that dock, the same as tapping it in the list. Interview me with questions, one at a time, and then write a PRD in `docs/prd-map-chance-pins.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 3. "Why this dock?" callout

One line under the suggested dock explaining the trade-off in plain words, e.g. "1 min farther than
University Pl, but 100% vs 70% chance of room." Builds trust in a suggestion that isn't the closest.

> I want to add a feature to this app: under the suggested pick-up and drop-off dock, show a one-line "Why this dock?" callout that compares it with the closest dock in plain words, like "1 min farther than University Pl, but 100% vs 70% chance of room." It appears only when the suggested dock is not the closest one. Interview me with questions, one at a time, and then write a PRD in `docs/prd-why-this-dock.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 4. Live refresh before you leave

While the plan is on screen (before navigation), re-check the % every minute and show a small
"Updated just now" note, with a callout when something changes a lot ("Your pick-up dock dropped
to 40%: switch to Washington Pl?").

> I want to add a feature to this app: while a trip plan is on screen and navigation hasn't started, re-check the pick-up and drop-off % about once a minute and show "Updated N s ago". If the suggested dock changes or a % drops by a lot, show a callout offering the better dock with one tap. Interview me with questions, one at a time, and then write a PRD in `docs/prd-live-plan-refresh.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 5. What does the % mean? (first-use tip)

A small "?" next to the % that opens a two-sentence explanation the first time, and the 80% range in
words ("usually 3 to 8 bikes"). Riders new to probabilities read 70% as "probably fine" or "bad".

> I want to add a feature to this app: add a small "?" next to the % on the pick-up and drop-off docks that opens a short explanation of what the % and the range mean, in plain words, with an example. It opens by itself the first time someone sees a plan, and never again after they close it. Interview me with questions, one at a time, and then write a PRD in `docs/prd-chance-explainer.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 6. Saved places and recent trips

Home / Work / recent destinations as one-tap chips above the form, kept on the device.

> I want to add a feature to this app: let riders save places like Home and Work, and show their last few destinations as one-tap chips above the address boxes, so a regular trip takes one tap. Saved places stay on the rider's device only; nothing is sent to the server until they plan a trip. Interview me with questions, one at a time, and then write a PRD in `docs/prd-saved-places.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 7. E-bike preference

A toggle "Prefer e-bikes" that picks a start dock with an e-bike and shows e-bike counts. A first
version can use the live e-bike count only; an e-bike % would need a third model.

> I want to add a feature to this app: add a "Prefer e-bikes" toggle. When it's on, the planner favours pick-up docks that have an e-bike, shows how many e-bikes each has, and uses e-bike riding speed for the ride time. Interview me with questions, one at a time, and then write a PRD in `docs/prd-ebike-preference.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.

## 8. Reroute alerts that get noticed

During navigation, a reroute today is a banner change. Add a sound / vibration and a large
"New dock: X, Y min" card with Accept / Keep my dock, so a rider glancing at the phone can't miss it.

> I want to add a feature to this app: when the app reroutes a rider to a new drop-off dock during navigation, make it impossible to miss: vibrate the phone where supported, show a large card with the new dock, the time difference and the reason, and buttons to accept it or keep the current dock. Interview me with questions, one at a time, and then write a PRD in `docs/prd-reroute-alert.md` with: the problem, the user, acceptance criteria (things I can check on the screen), the data needed, the endpoint contract (method, path, request, response), and the screen. Do not write any code yet.
