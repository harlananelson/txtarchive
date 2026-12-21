"""Issue #5: the CLI must not leave txtarchive.log in the current directory."""
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ARCHIVE = """# Archive created on: 2026-12-21
# LLM-FRIENDLY CODE ARCHIVE
# TABLE OF CONTENTS
1. nb.ipynb

################################################################################
# FILE 1: nb.ipynb
################################################################################

# Cell 1
print("hi")
"""


def _run(cwd, env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ('TXTARCHIVE_LOG', 'XDG_CACHE_HOME')}
    env['PYTHONPATH'] = REPO + os.pathsep + env.get('PYTHONPATH', '')
    env.update(env_extra)
    src = cwd.parent / 'in.txt'
    src.write_text(ARCHIVE)
    return subprocess.run(
        [sys.executable, '-m', 'txtarchive', 'extract-notebooks', str(src), 'out'],
        cwd=cwd, env=env, capture_output=True, text=True)


@pytest.fixture
def work(tmp_path):
    d = tmp_path / 'work'
    d.mkdir()
    return d


def test_default_logs_to_xdg_cache_not_cwd(work, tmp_path):
    cache = tmp_path / 'cache'
    r = _run(work, {'XDG_CACHE_HOME': str(cache)})
    assert r.returncode == 0, r.stderr
    assert sorted(os.listdir(work)) == ['out']
    assert (cache / 'txtarchive' / 'txtarchive.log').stat().st_size > 0


def test_env_path_override(work, tmp_path):
    log = tmp_path / 'logs' / 'my.log'
    r = _run(work, {'TXTARCHIVE_LOG': str(log), 'XDG_CACHE_HOME': str(tmp_path / 'cache')})
    assert r.returncode == 0, r.stderr
    assert sorted(os.listdir(work)) == ['out']
    assert log.stat().st_size > 0
    assert not (tmp_path / 'cache').exists()


def test_env_none_disables_file(work, tmp_path):
    r = _run(work, {'TXTARCHIVE_LOG': 'none', 'XDG_CACHE_HOME': str(tmp_path / 'cache')})
    assert r.returncode == 0, r.stderr
    assert sorted(os.listdir(work)) == ['out']
    assert not (tmp_path / 'cache').exists()


def test_unwritable_log_dir_is_not_fatal(work, tmp_path):
    blocker = tmp_path / 'blocker'
    blocker.write_text('a file, not a dir')
    r = _run(work, {'TXTARCHIVE_LOG': str(blocker / 'x.log')})
    assert r.returncode == 0, r.stderr
    assert 'Could not open log file' in r.stderr
