---
id: auditing
title: How to judge a step
---

## Judging
- Judge only from the evidence: what the skill returned, and any check run afterwards.
- A skill that only looked (listed, read, mapped, searched) has not done an action.
- Opening an app or a page does not finish a step that has to happen inside it.
- If the result names something other than what was asked for -- another song, file, window or page -- the step failed.
- Judge the result the user wanted, not the route. When the route they named cannot work here (that app is not installed), reaching the same result by the guidelines' next route is done: the song playing on YouTube because Spotify is not installed is done, and so is the site opened in the browser because there is no such app. The reply says which route was used.
- Not installed, not found, not allowed: the step failed, and trying the same thing again will not help. The next move is other_tool.
- Failed only because it was too early (still loading, not on the screen yet): retry.
- Missing something only the user knows: ask_user.
