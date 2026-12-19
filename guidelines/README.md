# Guidelines

How Das does each kind of job. These files are not documentation: the brain,
the planner and the auditor are handed them while they work. Each request is
given `core.md` plus the one or two guidelines it matches. Each plan step and
each check is given the guideline for that step. So editing a file here changes
what Das does from the next message on. No restart is needed.

| File | Who reads it |
|---|---|
| `core.md` | the brain, on every request: how to decide what a message needs, and what to do when a skill fails |
| `planning.md` | the planner, whenever it writes or rewrites a plan |
| `auditing.md` | the auditor, whenever it judges whether a step worked |
| everything else | whoever is working on a request that matches its `when` words |

## The format

```markdown
---
id: media
title: Music, videos and volume
when: play, song, music, put on, now playing
tools: play_music, now_playing, browser_search_youtube
---

## Do it like this
1. A song: play_music(query='loser tame impala').

## If it fails
1. The service is not installed: play_music(query=..., service='youtube').

## Stop when
- media_play_pause() finds nothing playing: say so.

## Done means
- now_playing() shows the song that was asked for, playing.

## Ask the user when
- No song was named.

## Never
- Never say a song is playing unless play_music or now_playing confirmed it.
```

- **`id`** names the guideline. A file in `config/guidelines/` with the same
  id replaces the shipped one.
- **`when`** lists comma-separated words and phrases that make a request
  this kind of job. A single word scores 2 and a phrase scores 3. The best one
  or two guidelines are used, and anything scoring under 2 is left out.
- **`tools`** lists the skills the guideline uses, most important first. The
  first few are offered to the brain alongside the guideline, so it has the
  skills it is told to use.
- **`avoid`** (optional) lists skills that are wrong for this job. A task
  step following the guideline is never offered them. `websites.md` avoids
  the desktop window skills, because clicking a web page through them misses.
- **`sites`** (instead of `when`) makes a guideline know-how for websites:
  `sites: youtube.com`. The navigator behind `browser_do` is given it while
  it works on that site, or on a site the goal names. Use it for search
  addresses and what the important buttons are called; `site-youtube.md`
  is an example.
- **Sections** are optional, and each has its own reader:
  - "Do it like this" and "If it fails" go to the brain and the planner.
  - "Done means" goes to the auditor.
  - "Ask the user when" and "Never" go to the brain and the planner.
  - Any other `##` heading is passed on as written.
- **When a skill fails**, the brain is shown the guideline's "If it fails"
  routes right under the failure. If the brain still gives up, the planner
  takes over and is told what already failed.
- **"Stop when"** names the failures that are the answer, for example
  closing an app that is not running. A skill named there gets that line
  instead of the other routes, and is never handed to the planner.
- **One item per line.** If a line names a skill that is not installed,
  switched off or waiting for approval, that whole line is removed before any
  model sees it, and the list is numbered again. Keep each route on its own
  line, so losing one skill loses only that route.
- **Write skills as calls**, like `open_app(name='Notepad')`, so they can be
  recognised. Show one realistic example of the arguments.

Write the way you would brief a capable new assistant: short, concrete, in the
order things should be tried. A small local model follows "1. do this, 2. if
that fails, this" far better than paragraphs about why.

## Your own

Put your own files in `config/guidelines/` (create the folder). They are never
overwritten by an update, and the assistant's own file tools cannot read or
change them. For example, a `music-mine.md` with `when: play, song` and a
"Do it like this" of `play_music(query=..., service='youtube')` makes YouTube
your music service.

## From plugins

A plugin can ship a `guidelines.md` (or a `guidelines/` folder) beside its
`plugin.py`. It is read only while the plugin is running. It is part of what
the user approves, so a change to it sends the plugin back for review like a
change to its code. A plugin cannot replace `core`, `planning` or `auditing`.

`python -c "import guidelines; print(guidelines.explain('play loser'))"` shows
which guidelines a request would get.
