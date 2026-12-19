"""
python -m testbench [suites] [options]   -- see testbench/__init__.py and README.md
"""
import argparse
import importlib
import json
import os
import sys
import time
import traceback

from testbench import sandbox  # noqa: F401  (isolation first, before anything of Das's)
from testbench import report
from brains import meter  # noqa: E402

SUITES = ["browser", "windows", "alarms", "recorder", "navigator", "routing", "cost", "builder",
          "tasks"]
FAST = ["browser", "windows", "alarms"]


class Bench:
    """What the suites share for a run, made only when a suite needs it."""

    def __init__(self, args):
        self.args = args
        self.live = args.live
        self._sites = self._browser = self._pc = None

    @property
    def registry(self):
        return sandbox.registry()

    @property
    def sites(self):
        if self._sites is None:
            self._sites = sandbox.Sites()
        return self._sites

    @property
    def browser(self):
        if self._browser is None:
            self._browser = sandbox.Browser(headed=self.args.headed)
            self._browser.fresh()
            self._browser.bind_skills(self.registry)
        return self._browser

    @property
    def pc(self):
        if self._pc is None:
            self._pc = sandbox.SimulatedPC(self.registry)
        return self._pc

    def recorder(self):
        return sandbox.Recorder()

    def end_suite(self):
        if self._pc is not None:
            self._pc.restore()
            self._pc = None

    def close(self):
        self.end_suite()
        for thing in (self._browser, self._sites):
            if thing is not None:
                try:
                    thing.close()
                except Exception:
                    pass


def main():
    if sys.argv[1:2] == ["scorecard"]:
        from testbench import scorecard
        if "--rebuild" in sys.argv:
            print(f"history remade from {scorecard.rebuild()} run report(s)")
        print(f"wrote {scorecard.write_card()}")
        return 0
    parser = argparse.ArgumentParser(
        prog="python -m testbench",
        description="Measure Das's browser and Windows skills, and its choices, safely.")
    parser.add_argument("suites", nargs="*", help=f"any of {', '.join(SUITES)}, or all "
                                                  f"(default: {' and '.join(FAST)}, the fast ones)")
    parser.add_argument("--repeat", type=int, default=None,
                        help="times to run each case of a suite that uses the model (default 3; "
                             "the builder suite 1)")
    parser.add_argument("--only", default="", help="only cases whose name contains this")
    parser.add_argument("--model", default="", help="a model for every role, this run only: an Ollama tag, or provider:model "
                             "such as gemini:gemini-flash-latest")
    parser.add_argument("--live", action="store_true",
                        help="also run reversible Windows actions for real (opens and closes Calculator)")
    parser.add_argument("--headed", action="store_true", help="show the test browser window")
    parser.add_argument("--no-report", action="store_true", help="print only; write no report")
    args = parser.parse_args()

    chosen = SUITES if "all" in args.suites else (args.suites or FAST)
    unknown = [s for s in chosen if s not in SUITES]
    if unknown:
        parser.error(f"no suite called {', '.join(unknown)}; there are {', '.join(SUITES)}")
    if args.model:
        sandbox.use_model(args.model)

    bench = Bench(args)
    run = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "suites": [], "brain": "",
           "args": {k: v for k, v in vars(args).items()}}
    began = time.time()
    try:
        for suite_name in chosen:
            module = importlib.import_module(f"testbench.suites.{suite_name}")
            wanted = args.repeat if args.repeat is not None else getattr(module, "REPEAT", 3)
            # A suite without a model is the same every time -- unless it drives the
            # real screen, where timing varies (REPEAT says so).
            repeat = max(1, wanted) if (module.MODEL or hasattr(module, "REPEAT")) else 1
            if module.MODEL and not run["brain"]:
                sandbox.registry()
                run["brain"] = sandbox.brain_label()
            print(f"\n== {module.TITLE}" + (f"  (each case x{repeat}, {run['brain']})" if module.MODEL else ""),
                  flush=True)
            suite = {"name": suite_name, "title": module.TITLE, "model": module.MODEL, "cases": []}
            try:
                cases = module.cases(bench)
            except Exception as e:
                print(f"   could not set up: {type(e).__name__}: {e}")
                suite["error"] = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
                run["suites"].append(suite)
                continue
            for name, check in cases:
                if args.only and args.only.lower() not in name.lower():
                    continue
                case = {"name": name, "runs": []}
                for attempt in range(repeat):
                    started = time.time()
                    # Every model call the case makes, whatever route it takes.
                    gauge, gauge_token = meter.start()
                    try:
                        passed, detail, transcript = check()
                    except Exception as e:
                        passed, detail = False, f"raised {type(e).__name__}: {e}"
                        transcript = traceback.format_exc().splitlines()[-12:]
                    finally:
                        meter.finish(gauge_token)
                    models = gauge.summary()
                    case["runs"].append({"passed": passed, "detail": str(detail),
                                         "seconds": round(time.time() - started, 2),
                                         "models": models,
                                         "transcript": [str(line) for line in transcript]})
                    mark = "skip" if passed is None else ("ok  " if passed else "FAIL")
                    cost = (f", {models['calls']} model calls, {models['input'] + models['output']:,} tokens"
                            if models["calls"] else "")
                    used = models.get("by_model") or {}
                    if args.model and any(m != args.model.partition(":")[2] and m != args.model
                                          for m in used):
                        # A backup answered: this case did not test only the model asked for.
                        cost += ", answered by " + ", ".join(f"{m} x{n}" for m, n in used.items())
                    print(f"   {mark} {name}" + (f"  [{attempt + 1}/{repeat}]" if repeat > 1 else "")
                          + f"  -- {str(detail)[:150]}  ({time.time() - started:.1f}s{cost})", flush=True)
                suite["cases"].append(case)
            bench.end_suite()
            run["suites"].append(suite)
    except KeyboardInterrupt:
        print("\nStopped -- reporting what ran.")
    finally:
        bench.close()
    run["seconds"] = round(time.time() - began, 1)

    summary = report.summarise(run)
    print("\n" + summary["text"])
    if not args.no_report:
        path = report.write(run)
        print(f"Report: {path}")
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
