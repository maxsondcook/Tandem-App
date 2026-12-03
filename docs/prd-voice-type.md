# PRD: Voice type a start or destination

## Problem

Typing a New York address on a phone is slow, and a wrong character sends the rider into the wrong suggestion list. Riders should be able to speak a starting place, a destination, or both, and still confirm the place from the existing suggestion list before a route is requested.

## User

A Tandem rider on the "Where to?" screen who can speak a place name or street address. They may voice-type one box and type the other. Typing, "Use my location," suggestions, and "Get route" stay available.

## Acceptance criteria

- If the browser has speech recognition, each address box shows a microphone button beside the text field. The start box still has "Use my location."
- If the browser has no speech recognition, neither microphone button is shown. Typing and suggestions work as they do today.
- Tapping the microphone for "Starting from" or "Destination" asks for microphone permission if needed, then listens only for that box. The button label changes to "Listening…".
- Recognized words replace that box's text as the rider speaks. After the text has at least 3 characters, the existing suggestion list opens for that box.
- The rider still chooses a suggestion, or edits the text, before "Get route." Speaking does not request a route by itself.
- Speaking "stop" or "off" (alone, or as the end of the phrase) ends listening. Those words are not left in the address box. The button returns to its idle label. The suggestion list stays open when the remaining text is at least 3 characters.
- Tapping the other box's microphone moves listening to that box. Only one box listens at a time.
- Starting a voice entry in "Starting from" clears "Current location," the same way typing in that box does.
- If the rider denies microphone permission, both microphone buttons are hidden for the rest of the visit. The address boxes remain usable by typing. No error banner replaces the form.

## Data needed

No new stored data. The browser turns speech into text on the device. That text is the same address string the box already sends to suggestion lookup. A picked suggestion is still remembered as a place id or as coordinates plus a label, exactly as a typed pick is today.

## Endpoint contract

No new endpoint. Speech never leaves the browser as audio.

Once the spoken text is in the box, the page uses the current suggestion API:

- Method: `GET`
- Path: `/api/suggest?q={text}&session={session}`
- Request: `q` is the current text in the box. `session` is the existing suggestion session id.
- Response: the current JSON list of up to 5 places (`label`, `detail`, and either `place_id` or `lat`/`lon`). Errors keep the current error text in the suggestion list.

Choosing a Google suggestion still calls `POST /api/place` with `{ "place_id": "..." }` and uses the current response (`lat`, `lon`, `label`, `address`).

## Screen

On "Where to?":

- "Starting from" row: address field, microphone button, "Use my location."
- "Destination" row: address field, microphone button.
- Idle button label: "Speak."
- Listening button label: "Listening…".
- The suggestion dropdown under that field behaves as it does for typing, including keyboard and click selection.
- Hidden microphone buttons leave the current layout otherwise unchanged.
