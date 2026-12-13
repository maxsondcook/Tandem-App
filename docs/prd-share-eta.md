# PRD: Share my ETA

## Problem

When you bike to meet someone, they don't know when you'll get there. Texting "on my way" from a bike isn't safe, and the time you guessed at the start goes stale the moment a dock is empty or full. Tandem already knows where the rider is and when they'll arrive (it reroutes around full docks), but nobody else can see it.

It also helps growth: every shared link puts Tandem in front of someone who doesn't use it yet, with a "Plan your own ride" button when the ride is over.

## User

- **The rider**: has a plan open, about to leave or already riding. One tap, then back to the ride.
- **The friend**: gets a link in iMessage, WhatsApp or anywhere. No app, no account, no sign-in. Opens it on a phone.

## Acceptance criteria

Rider:
- Once a bike trip is planned, a "Share your ETA" card shows under the arrival time, and under the navigation bar while navigating. Not on the walk-only view.
- Tapping Share makes a link and opens the phone's share sheet. Where there isn't one (a laptop), the link is copied, and the card says so. If both fail, the card shows the link to copy by hand.
- While sharing, the card says "Sharing your ETA live", with Send link (share it again) and Stop.
- The rider's page sends its position every 10 s on a real ride (GPS) and every 2 s in the simulation (it moves 10 to 60 times faster).
- After a reroute (dock full, no bike), the new route and docks go out with the next position, so the friend's map and time follow.
- On arrival the card says the link shows "Arrived" for 30 minutes, then stops working. Planning a new trip or ending the simulation stops sharing.
- A reload mid-ride keeps sharing (the link is kept in the tab's session storage).

Friend (`/s/<id>`):
- Shows "Arriving around 6:45 PM", minutes to go, and what the rider is doing: walking to the pick-up dock, biking to the drop-off dock, or walking to the destination.
- A map with the rider's moving dot, the route they have left, and the dock and destination pins. Refreshes every 5 s.
- A simulated ride is tagged "Simulated ride", so a demo is never mistaken for a real ride.
- After arrival: "Arrived at 6:28 PM". Once the link ends: "This ride is over", with a "Plan your own ride" button.

## Privacy

- Positions are kept in server memory only, never in Postgres or the logs, and deleted when the link ends.
- A link ends at the first of: the rider arrives (+30 min), taps Stop, sends nothing for 20 min, or 3 hours after it was made.
- The friend never sees the start address or the walk from it to the pick-up dock. They see the dot from the moment sharing starts.
- The link id is random (about 96 bits), so links can't be guessed. Only the rider's page has the separate key that can move the dot or stop the link.
- The friend's page isn't cached, isn't indexed, and sends no referrer.

## Endpoint contract

- `POST /api/share` with `{legs: [{mode, path, seconds}], leg, destination, start_dock, end_dock, arrive_at, simulated, position?}` returns `201 {id, key, path: "/s/<id>", expires_at}`.
- `POST /api/share/<id>/position` with `{key, lat, lon, heading?, seconds_left?, leg?, arrived?, simulated?, legs?, start_dock?, end_dock?}` returns `{ok, arrived, expires_at}`. A real ride sends only where it is, and the server works out the leg and time left from the route. Wrong key: 403. Link over: 410.
- `POST /api/share/<id>/end` with `{key}` ends the link.
- `GET /api/share/<id>` returns what the friend's page shows, never the key. Unknown or ended: 404.
- `GET /s/<id>` serves the page.
- Position and view calls have their own rate limit (`SHARE_RATE_LIMIT_PER_MIN`, default 120 per IP).

## Limits (on purpose, for now)

- A redeploy ends every live link, since they live in memory. Fine for rides under an hour.
- Works with one gunicorn worker (our setup today). With more workers we'd move shares to Postgres or Redis.
- On a real ride the page has to stay open for positions to go out (same as GPS guidance today). Phones pause background tabs.
- No push or "they're 2 minutes away" alert for the friend. The page just updates.

## Open questions for the team

1. Should the share text name the destination ("on my way to Washington Square Park")? Right now it doesn't, since a saved place can be a home address.
2. Is 30 minutes after arrival the right time to keep "Arrived" up?
3. Do we want this on the final demo? It's a good live moment: share to a teammate's phone, then start the simulated ride.
