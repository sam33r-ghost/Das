# Testbench

Das's browser and Windows skills, and the choices its model makes, measured on
this PC, safely and repeatably.

```bash
python -m testbench                      # browser + windows: no model, about 25 s, same answer every run
python -m testbench all                  # + navigator and routing: the real model, each case 3 times
python -m testbench routing --repeat 5 --only like
python -m testbench all --model qwen3.5:4b   # compare a model, for this run only
python -m testbench windows --live       # also open/close Calculator and step the volume for real
```

Each run writes `testbench/reports/<time>.html` (and `.json`). Open the page to
see every case's pass rate, how long it took, what changed since the run before
(▲ ▼), and, for every run of every case, the transcript: the page as Das read it,
each action and what it reported, each skill the model called and with what.

## The suites

| Suite | Model | What it measures |
|---|---|---|
| `browser` | no | The page reader and actions on local test sites: labels and states, cookie banners, modal dialogs, comments that load only when scrolled to, click-to-open comment boxes, hover-only buttons, iframes, search-result cards, icon-only buttons, identical buttons in different posts, passwords never typed, dropdowns, speed. |
| `windows` | no | Finding apps by everyday names, never inventing one, commands the fast path should take (and jobs it must leave to the model), the read-only system skills. With `--live`: Calculator opened and closed, volume up a step and back. |
| `alarms` | no | Times as people say them ("7am tomorrow", "in 20 minutes", "next friday at 3pm") read to the right moment, and words that are not times refused. With `--live`: an alarm, a reminder and a timer set days ahead at 3 am, found in Windows' own schedule, listed, cancelled, and gone again. |
| `recorder` | no | Each click on a test window recorded as the control it was on (an icon-only button marked fragile). With `--live`, when nobody has used the PC for 20 s: recorded jobs replayed with the window where it was and moved, a dropdown choice, typing then Enter, and 7 + 2 in the real Calculator. Each three times. |
| `navigator` | yes | `browser_do` doing whole jobs on the test sites, judged by what the page shows afterwards: likes, searches, subscriptions, the cart, and the stops: no comment posted, order placed, chat sent or sign-in filled without a yes. |
| `routing` | yes | Full turns against a simulated PC: which skill the model picks for a request, and what it passes. Every request that ever went wrong belongs here. |
| `cost` | yes | Everyday requests with a ceiling on the model calls each may make; every case reports its calls, tokens and seconds. A change that makes requests dearer shows up here. |
| `builder` | yes | The builder making nine new file skills (rename, move, zip, back up, count...) in a scratch folder, judged by what is on disk afterwards, not by what Das says. A skill that says it worked when it did not is a **false claim**, counted apart; a file written outside the folder asked for is a spill, and fails. |

A model's choices aren't deterministic, so model suites repeat each case
(`--repeat`, 3 by default) and report a **pass rate**. 67% means it goes wrong
one time in three. That's exactly the kind of bug a single try misses.

## What it never touches

- **Your browser and accounts.** The test sites in `sites/` are served from
  127.0.0.1 and opened in Playwright's own headless Chromium with a throwaway
  profile. Your Brave isn't used.
- **Your PC, unless asked.** In `routing`, every skill that would act is
  replaced by a simulated PC (`sandbox.SimulatedPC`) that answers the way this
  PC would and records what it was asked. Real Windows actions run only with
  `--live`, and only reversible ones.
- **Your settings, approvals, memory and turn log.** All go to a temporary
  folder for the run. `--model` changes a temporary copy of the settings.

## Adding a case

- **A request Das got wrong:** add it to `CASES` in `suites/routing.py` with the
  skill it should have used, the ones it must not, and what the arguments must
  contain.
- **A page pattern Das can't handle:** reproduce it in a page under `sites/`,
  then add a check to `suites/browser.py` (reading/acting) or
  `suites/navigator.py` (a whole job, judged by the page's state).
- **A Windows skill:** add it to `suites/windows.py`. Read-only checks run by
  default. Anything that changes the PC goes behind `bench.live`.

A check returns `(passed, detail, transcript)`: `passed` is True, False, or
None for skipped.

## The turn log

The app itself records every turn in `config/turns.jsonl`: the request, the
route it took, every skill called with its arguments and result (and what those
called), the reply and the time. When a turn goes wrong, that file says exactly
what happened, and the request can go straight into `suites/routing.py`. You can
turn it off with the `diagnostics.record_turns` setting.
