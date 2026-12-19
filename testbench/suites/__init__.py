"""
Each suite module has:

    TITLE     what it measures, one line
    MODEL     True when it calls the real model (slow; its cases are repeated)
    NEEDS     what it needs from the bench: "browser", "sites", "pc", "registry"
    cases(bench) -> [(name, check)], where check() returns (passed, detail, transcript)
"""
