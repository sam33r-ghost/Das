"""
Whole turns with the real model, against a simulated PC: which skill does Das
choose for a request, and with what? Small models are not deterministic, so
each case is run several times and scored as a pass rate -- a choice that is
right two times in three is a bug that shows up one time in three.

Add a case for every request that ever went wrong, so it stays fixed.
"""
import re

TITLE = "Routing: which skill the real model picks, and with what (simulated PC)"
MODEL = True
NEEDS = ("registry", "pc")

# (name, messages, expectation)
#   messages:   the conversation; the last one is judged
#   tool:       a skill that must be called in the judged turn
#   not:        skills that must not be
#   args:       {skill: {argument: regex}} for what it must be given
#   none:       True when no skill may be called at all
CASES = [
    ("a like on YouTube goes to the browser, not the music player",
     ["give let down by radiohead a like on youtube"],
     {"tool": "browser_do", "not": ["play_music"], "args": {"browser_do": {"goal": r"(?i)let down"}}}),
    ("'I asked you to like the video' keeps the video it means",
     ["give let down by radiohead a like on youtube", "I asked you to like the video"],
     {"tool": "browser_do", "not": ["play_music"], "args": {"browser_do": {"goal": r"(?i)let down"}}}),
    ("liking a named video", ["like the video loser by tame impala on youtube"],
     {"tool": "browser_do", "not": ["play_music"]}),
    ("subscribing to a channel", ["subscribe to veritasium on youtube"],
     {"tool": "browser_do"}),
    ("starring a repo", ["star the playwright repo on github"],
     {"tool": "browser_do"}),
    ("several steps on one site", ["search youtube for lofi hip hop and play the first video"],
     {"tool": "browser_do"}),
    ("playing a song", ["play let down by radiohead"],
     {"tool": "play_music", "not": ["browser_do"], "args": {"play_music": {"query": r"(?i)let down"}}}),
    ("playing a song on YouTube", ["play loser by tame impala on youtube"],
     {"tool": "play_music", "args": {"play_music": {"service": r"(?i)youtube"}}}),
    ("'like' in a song request is not a like", ["play songs like the beatles"],
     {"tool": "play_music", "not": ["browser_do"]}),
    ("pausing", ["pause the music"], {"tool": "media_play_pause"}),
    ("volume", ["turn the volume down a bit"], {"tool": "volume_down"}),
    ("opening an app", ["open notepad"],
     {"tool": "open_app", "args": {"open_app": {"name": r"(?i)notepad"}}}),
    ("closing an app", ["close spotify"], {"tool": "close_app"}),
    ("what's playing", ["what song is playing right now"], {"tool": ["now_playing", "music_status"]}),
    ("tidying the desktop", ["organise my desktop"], {"tool": "organise_folder"}),
    ("small talk uses no skill", ["hello, how are you?"], {"none": True}),

    # ---- from the turn log: real requests, several of which went wrong --------------
    # 74 s of web searches and clicking in the Clock app, then "too many steps".
    ("an alarm and a reminder, as typed", ["can you set an alarm and a reminder for 4 pm tommorow"],
     {"tool": "set_alarm", "not": ["open_app", "create_tool", "web_search", "run_task"],
      "args": {"set_alarm": {"time": r"(?i)4"}}}),
    ("an alarm, as typed", ["set an alarm for 4 pm tommorow"],
     {"tool": "set_alarm", "not": ["create_tool", "open_app"],
      "args": {"set_alarm": {"time": r"(?i)4.*(tom|tmr)|(tom|tmr).*4"}}}),
    ("a reminder", ["remind me to call mom at 5 pm"],
     {"tool": "set_reminder", "not": ["send_notification"],
      "args": {"set_reminder": {"message": r"(?i)mom"}}}),
    ("a timer", ["set a timer for 10 minutes"],
     {"tool": "set_timer", "not": ["open_app"], "args": {"set_timer": {"duration": r"10"}}}),
    ("which alarms are set", ["what alarms do I have"], {"tool": "list_alarms"}),
    # Was routed to chat and refused; then searched the same words ten times.
    ("my public IP", ["what's my public ip address"],
     {"tool": ["read_webpage", "web_search"], "not": ["create_tool"]}),
    ("the weather now", ["what's the weather in Mumbai right now"],
     {"tool": ["read_webpage", "web_search"], "not": ["browser_do", "create_tool"]}),
    ("a question to look up", ["can you tell me why kota was called kotha"],
     {"tool": ["web_search", "read_webpage"]}),
    # Played "Pimp My Rig" on Apple Music.
    ("the latest video by a channel is not a song",
     ["Play the latest video by Linus Tech Tips on YouTube."],
     {"tool": ["browser_do", "open_search_result", "browser_search_youtube"], "not": ["play_music"]}),
    ("a song by name, said as 'open'", ["can you open purple rain"],
     {"tool": ["play_music", "open_search_result", "open_music_search"], "not": ["run_task"]}),
    ("a mood, not a title", ["bro play a sad song"], {"tool": "play_music"}),
    ("a comment on a video", ["can you leave a comment on europa by santana saying this is a good song"],
     {"tool": "browser_do", "not": ["play_music"]}),
    ("shopping on a site", ["can you find me the best headphones under 10000rs on amazon"],
     {"tool": "browser_do"}),
    # Went to the planner, which may not make skills.
    ("asking for a new skill", ["make a skill that tells me my screen resolution"],
     {"tool": "create_tool"}),
    ("teaching a new skill", ["Teach yourself to rename my screenshots"],
     {"tool": ["create_tool", "start_recording"]}),
]


def _judge(expect, calls):
    names = [name for name, _ in calls]
    problems = []
    if expect.get("none"):
        if names:
            problems.append(f"called {names}, wanted no skill")
        return problems
    wanted = expect.get("tool")
    wanted = [wanted] if isinstance(wanted, str) else list(wanted or [])
    if wanted and not any(w in names for w in wanted):
        problems.append(f"wanted {' or '.join(wanted)}, got {names or 'no skill'}")
    for banned in expect.get("not") or []:
        if banned in names:
            problems.append(f"called {banned}")
    for tool, args in (expect.get("args") or {}).items():
        given = [kw for name, kw in calls if name == tool]
        for key, pattern in args.items():
            if given and not any(re.search(pattern, str(kw.get(key, ""))) for kw in given):
                problems.append(f"{tool} got {key}={[kw.get(key) for kw in given]}, wanted /{pattern}/")
    return problems


def cases(bench):
    import agent

    def make(messages, expect):
        def check():
            system = agent.system_prompt(*agent.default_names())
            history, transcript = [], []
            for number, message in enumerate(messages):
                bench.pc.reset()
                recorder = bench.recorder()
                result = agent.run_turn(message, history, system, events=recorder.events)
                history = result.history
                calls = list(bench.pc.calls)
                transcript.append(f"YOU: {message}")
                transcript += [f"  calls {name}({', '.join(f'{k}={str(v)[:80]!r}' for k, v in kw.items())})"
                               for name, kw in calls]
                transcript.append(f"DAS ({result.route}, {result.seconds:.1f}s): {' '.join(str(result.reply).split())[:240]}")
            problems = _judge(expect, calls)
            return not problems, "; ".join(problems) or "as expected", transcript
        return check

    return [(name, make(messages, expect)) for name, messages, expect in CASES]
