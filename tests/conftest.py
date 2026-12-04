import pytest
from datetime import datetime

from tests import env_info

ENV_INFO_KEY = pytest.StashKey[dict]()


def _get_env_info(config):
    """Collect the environment info once per session."""
    if ENV_INFO_KEY not in config.stash:
        try:
            config.stash[ENV_INFO_KEY] = env_info.collect(
                config.rootpath, verbose=config.option.verbose > 0
            )
        except Exception as exc:  # never break the test session
            config.stash[ENV_INFO_KEY] = {"error": repr(exc)}
    return config.stash[ENV_INFO_KEY]


def pytest_report_header(config):
    """Summarize e2e repo, kytos/napps versions and test env vars."""
    info = _get_env_info(config)
    if "error" in info:
        return [f"e2e env info: failed to collect ({info['error']})"]
    return env_info.header_lines(info, verbose=config.option.verbose > 0)


@pytest.fixture(scope="session", autouse=True)
def _record_env_info(request, record_testsuite_property):
    """Store the same env info as testsuite properties in --junitxml."""
    info = _get_env_info(request.config)
    if "error" in info:
        return
    for name, value in env_info.junit_properties(info):
        record_testsuite_property(name, value)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    report.start = call.start
    report.stop = call.stop


def pytest_terminal_summary(terminalreporter):
    terminalreporter.ensure_newline()
    terminalreporter.section('start/stop times', sep='-', bold=True)
    for stat in terminalreporter.stats.values():
        for report in stat:
            if not hasattr(report, "outcome"):
                continue
            if report.outcome == "rerun" and report.when in ("call", "setup"):
                terminalreporter.write_line(f"rerun: {report.rerun}")
                start = datetime.fromtimestamp(report.start)
                stop = datetime.fromtimestamp(report.stop)
                terminalreporter.write_line('{id:20}: {start:%Y-%m-%d,%H:%M:%S.%f} - {stop:%Y-%m-%d,%H:%M:%S.%f}'.format(id=report.nodeid, start=start, stop=stop))
                terminalreporter.write_line(f"{report.longrepr}")
            if report.outcome == "failed" and report.when in ("call", "setup"):
                start = datetime.fromtimestamp(report.start)
                stop = datetime.fromtimestamp(report.stop)
                terminalreporter.write_line('{id:20}: {start:%Y-%m-%d,%H:%M:%S.%f} - {stop:%Y-%m-%d,%H:%M:%S.%f}'.format(id=report.nodeid, start=start, stop=stop))
