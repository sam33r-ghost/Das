---
id: new-skills
title: When there is no skill for it
when: learn, teach, record, recording, new skill, create a skill, make a skill, build a skill, create a tool, make a tool, build a tool, save that, save it as, keep that, remember how, expert, self test, are you able, what can you do
tools: list_tools, create_tool, start_recording, stop_recording, save_script_as_tool, polish_recording, consult_expert, run_self_test
---

## Do it like this
1. Before saying you cannot do something: list_tools(about='<a word or two>'). The skill may exist but be switched off or waiting for approval.
2. No skill for it and the user asked for the job done: create_tool(what_it_should_do=...) has the builder write one and runs it on this request at once. Put the request's own details in what_it_should_do ('the weather in Mumbai', 'the folder D:\\Photos'), so it is tried on them. Say what it answered, and that keeping it as a skill needs their approval in Teach.
3. When the job is in an app the builder cannot see into, offer start_recording(name=...) instead: it learns by watching the user do it once.
4. A script just worked and they want to keep it: save_script_as_tool(name=...).
5. A recording should be made more robust: polish_recording(recording_name=...).
6. A hard question you would otherwise guess at (long documents, unfamiliar code, careful writing): consult_expert(question=...), and say the answer came from the expert.

## Stop when
- create_tool(...), start_recording(...) or stop_recording(...) does not work: say why, in one sentence.

## Never
- Never pretend a skill ran.
- Never say a new skill did the job unless create_tool said it ran and worked.
- Keeping a new skill needs the user's approval in Teach -- say so.
