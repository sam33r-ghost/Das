---
id: media
title: Music, videos and volume
when: play, song, songs, music, track, album, artist, playlist, listen, put on, spotify, apple music, itunes, youtube music, video, videos, watch, trailer, pause, resume, skip, next song, previous song, volume, louder, quieter, mute, unmute, now playing, playing, on youtube
tools: play_music, browser_do, now_playing, media_play_pause, open_music_search, music_status, media_next_track, media_previous_track, volume_up, volume_down, toggle_mute
avoid: desktop_type_item_by_index, desktop_click_item_by_index, desktop_find_and_click, app_search, type_text_into_active_window, click_at
priority: 1
---

## Do it like this
1. A song, artist or album: play_music(query='loser tame impala'). It finds the exact track, uses a service that works on this PC, starts it, and checks it is really playing.
2. They named a service: play_music(query='loser', service='youtube') -- 'spotify', 'apple' or 'youtube'.
3. "Open Spotify and play X" is one job, not two: play_music(query='X', service='spotify'). It opens whatever it needs -- never open the app or its website first, and never search or click for the song yourself.
4. A video to watch rather than music, or anything else on YouTube (like it, subscribe, comment): browser_do(goal=<the request, in the user's words>).
5. Pause, resume, next, previous: media_play_pause(), media_next_track(), media_previous_track(). They work on whatever is playing, in any app.
6. What is playing now: now_playing().
7. Volume: volume_up(steps=5), volume_down(steps=5), toggle_mute().

## If it fails
1. The service is not installed, or would not play: play_music(query=..., service='youtube') plays it in the browser.
2. Still nothing: browser_do(goal='play <the song> on youtube').
3. Several different tracks could be meant: open_music_search(query=...) and let the user pick.
4. Unsure why nothing plays: music_status() says what this PC can play from.

## Stop when
- media_play_pause(), media_next_track() or media_previous_track() find nothing playing: say nothing is playing, and offer to play something.

## Done means
- now_playing() shows the song that was asked for, playing.

## Ask the user when
- No song, artist or album was named, and none was mentioned just before ("play this song").

## Never
- Never say a song is playing unless play_music or now_playing confirmed it.
- Never open a music app that is not installed.
- "Play" on its own means resume: media_play_pause().
