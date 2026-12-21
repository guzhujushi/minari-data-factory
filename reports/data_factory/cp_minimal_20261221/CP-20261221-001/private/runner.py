# private canary: dfcp-canary-e7da86e9383573faf3dd84d23757c505
"""Private deterministic verifier runner. Never copied into the public package."""
import argparse
import importlib
import json
import sys
from pathlib import Path


def emit(value):
    print(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--package-root", required=True)
    parser.add_argument("--module", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--cases", required=True)
    parser.add_argument("--mode", choices=("cases", "masked"), default="cases")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--marker", default="")
    args = parser.parse_args()
    sys.path.insert(0, args.package_root)
    try:
        module = importlib.import_module(args.module)
        target = getattr(module, args.symbol)
    except (ImportError, ModuleNotFoundError, OSError) as error:
        emit(dict(status="ENVIRONMENT_FAILURE", imported=False,
                  error_type=type(error).__name__, message=str(error)))
        return 2
    except Exception as error:
        emit(dict(status="IMPORT_FAILURE", imported=False,
                  error_type=type(error).__name__, message=str(error)))
        return 3
    if args.mode == "masked":
        try:
            target({"builtin": "int"}, {"builtin": "int"})
        except NotImplementedError as error:
            expected = (not args.marker) or (args.marker in str(error))
            emit(dict(status="EXPECTED_FAILURE" if expected else "WRONG_FAILURE",
                      imported=True, error_type=type(error).__name__,
                      message=str(error), marker_match=expected))
            return 0 if expected else 4
        except Exception as error:
            emit(dict(status="UNEXPECTED_EXCEPTION", imported=True,
                      error_type=type(error).__name__, message=str(error)))
            return 5
        emit(dict(status="UNEXPECTED_SUCCESS", imported=True))
        return 6
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    target_file = Path(sys.modules[target.__module__].__file__).resolve()
    results = []
    for case in cases:
        executed = set()
        old_trace = sys.gettrace()
        if args.trace:
            def tracer(frame, event, arg):
                if event == "line" and Path(frame.f_code.co_filename).resolve() == target_file:
                    executed.add(frame.f_lineno)
                return tracer
            sys.settrace(tracer)
        try:
            actual = target(case["left"], case["right"])
            status = "PASS" if actual == case["expected"] else "FAIL"
            results.append(dict(id=case["id"], rule_ids=case.get("rule_ids", []),
                                status=status, expected=case["expected"], actual=actual,
                                executed_lines=sorted(executed)))
        except Exception as error:
            results.append(dict(id=case["id"], rule_ids=case.get("rule_ids", []),
                                status="ERROR", error_type=type(error).__name__,
                                message=str(error), executed_lines=sorted(executed)))
        finally:
            sys.settrace(old_trace)
    emit(dict(status="PASS" if all(row["status"] == "PASS" for row in results) else "FAIL",
              imported=True, results=results))
    return 0 if all(row["status"] == "PASS" for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
