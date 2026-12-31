"""One test process: list what discovery finds, or run it and record every outcome."""
import json
import os
import sys
import traceback
import unittest


def _ids(suite):
    for item in suite:
        yield from _ids(item) if isinstance(item, unittest.TestSuite) else [item.id()]


def _attempts():
    try:
        with open(os.environ["SARAH_NET_LOG"], encoding="utf-8") as log:
            return log.read().splitlines()
    except FileNotFoundError:
        return []


class Record(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ran, self.failed, self.seen = [], [], 0

    def note(self, kind, test, err=None, line=None):
        if err is not None:
            report = traceback.format_exception_only(err[0], err[1])[-1].strip().split("\n")
            # unittest wraps an unimportable file; the reason is the last line, not the first.
            line = report[-1 if type(test).__name__ == "_FailedTest" else 0]
        self.failed.append((kind, test.id() if test else "", line))

    def check_network(self, test):
        attempts = _attempts()
        if len(attempts) > self.seen:
            self.note("failures", test, line=f"tried the network: {attempts[self.seen]}")
            self.seen = len(attempts)

    def startTest(self, test):
        self.check_network(None)
        self.ran.append(test.id())
        super().startTest(test)

    def stopTest(self, test):
        self.check_network(test)
        super().stopTest(test)

    def addError(self, test, err):
        self.note("errors", test, err)
        super().addError(test, err)

    def addFailure(self, test, err):
        self.note("failures", test, err)
        super().addFailure(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            kind = "failures" if issubclass(err[0], test.failureException) else "errors"
            self.note(kind, subtest, err)
        super().addSubTest(test, subtest, err)

    def addUnexpectedSuccess(self, test):
        self.note("unexpected successes", test, line="passed, but is marked expectedFailure")
        super().addUnexpectedSuccess(test)


def main(mode, pattern, out):
    sys.path[0] = os.getcwd()
    suite = unittest.defaultTestLoader.discover("tests", pattern)
    if mode == "list":
        report = {"ids": list(_ids(suite))}
    else:
        runner = unittest.TextTestRunner(resultclass=Record, warnings="default", verbosity=1)
        result = runner.run(suite)
        result.check_network(None)
        report = {"ran": result.ran, "failed": result.failed, "skipped": len(result.skipped)}
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(report, handle)
    return 1 if report.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
