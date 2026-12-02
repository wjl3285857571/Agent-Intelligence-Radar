"""Exercise bridge input rejection without starting a browser."""
import json
import os
import subprocess
from pathlib import Path

import pytest


BRIDGES = Path(__file__).resolve().parents[2] / 'examples' / 'browser_bridge'


@pytest.mark.parametrize('script', [
    'douyin_detail', 'douyin_session', 'keyword_search', 'weibo_guest',
    'x_search_session', 'x_timeline', 'zhihu_guest',
])
@pytest.mark.parametrize('url', ['', 'https://example.invalid/'])
def test_invalid_input_is_rejected_before_browser(tmp_path, script, url):
    marker = tmp_path / 'started'
    browser = tmp_path / 'fake-bridge'
    browser.write_text('#!/bin/sh\ntouch "$MARKER"\nexit 1\n')
    browser.chmod(0o755)
    # 显式 AIR_BRIDGE_BIN：默认桥是仓库自带适配器，这条用例只关心「没进桥」。
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}",
               MARKER=str(marker), AIR_BRIDGE_BIN='fake-bridge')
    result = subprocess.run(['bash', BRIDGES / f'{script}.sh', url], env=env,
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert json.loads(result.stdout)['error_class'] == 'INPUT_ERROR'
    assert not marker.exists()
