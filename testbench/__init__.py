"""
The testbench: Das's browser and Windows skills, and its choices, measured.

    python -m testbench                    browser + windows: fast, no model, same answer every run
    python -m testbench all                + navigator and routing: the real model, repeated
    python -m testbench routing --repeat 5 --only like
    python -m testbench --help

Nothing it does touches your accounts, your approvals, your memory or your
settings: websites are local pages served from this PC and opened in a
throwaway headless browser, skills that would act on the PC are simulated, and
approvals, memory and the turn log go to temporary files. Windows actions run
for real only with --live, and only reversible ones.

Every run writes testbench/reports/<time>.html and .json, compared with the run
before it, so a change that makes things worse shows up as a regression.
"""
