"""
What everyday requests cost: model calls, tokens and seconds, with the real
model on a simulated PC.

Speed and quota are spent per model call -- a local call is seconds, a cloud
call is a request against a per-minute and per-day limit -- so each case has a
ceiling on the calls one request may make, and fails above it. Tokens and
seconds are measured for every case (the runner's meter) and shown in the
report, so a change that makes requests cheaper or dearer shows up as a number.
"""
TITLE = "Cost: model calls, tokens and time for everyday requests (simulated PC)"
MODEL = True
NEEDS = ("registry", "pc")

# (name, messages, most model calls the last message may make, skill it must use)
CASES = [
    ("small talk", ["hello"], 1, None),
    ("a question to answer", ["what's the capital of australia?"], 1, None),
    ("an instant command", ["open notepad"], 0, "open_app"),
    ("one skill", ["play let down by radiohead"], 2, "play_music"),
    ("one skill, said loosely", ["can you turn it down a bit, it's too loud"], 2, None),
    ("remembering something", ["remember that my sister is called priya"], 2, "remember"),
    ("two steps", ["open notepad and then turn the volume down"], 6, None),
    ("a follow-up", ["play let down by radiohead", "actually make it louder"], 2, None),
]


def cases(bench):
    import agent
    from brains import meter

    def make(messages, most, tool):
        def check():
            system = agent.system_prompt(*agent.default_names())
            history, transcript = [], []
            last = None
            for message in messages:
                bench.pc.reset()
                recorder = bench.recorder()
                gauge, token = meter.start()
                try:
                    result = agent.run_turn(message, history, system, events=recorder.events)
                finally:
                    meter.finish(token)
                last = gauge.summary()
                history = result.history
                names = [name for name, _ in bench.pc.calls]
                roles = ", ".join(f"{role} {v['calls']}x/{v['input'] + v['output']:,}t/{v['seconds']}s"
                                  for role, v in last["by_role"].items()) or "no model"
                transcript.append(f"YOU: {message}")
                transcript.append(f"  skills {names or '-'}; models: {roles}")
                transcript.append(f"DAS ({result.route}, {result.seconds:.1f}s): "
                                  f"{' '.join(str(result.reply).split())[:200]}")
            problems = []
            if last["calls"] > most:
                problems.append(f"{last['calls']} model calls, at most {most} wanted")
            if tool and tool not in [name for name, _ in bench.pc.calls]:
                problems.append(f"did not use {tool}")
            detail = (f"{last['calls']} calls, {last['input']:,} in + {last['output']:,} out "
                      f"tokens, {last['seconds']}s in models")
            return not problems, ("; ".join(problems) + " -- " if problems else "") + detail, transcript
        return check

    return [(name, make(messages, most, tool)) for name, messages, most, tool in CASES]
