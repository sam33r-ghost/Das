"""
================================================================
STEP EDITOR - now ui/flow_editor.py
================================================================
The step editor grew: every skill made in the app is a list of steps now, not
just recordings, and steps gained kinds (check, code), options (retries, what
to do on failure, saving a result for later steps) and the ability to run one
step or run from a step with each one lighting up as it goes. All of that is
ui/flow_editor.py. This name is kept so anything that imported StepEditor
still gets the editor -- the same arguments, the same Save behaviour.
"""
from ui.flow_editor import FlowEditorDialog as StepEditor  # noqa: F401
from ui.flow_editor import FlowEditor  # noqa: F401
