"""Small on-disk workspace settings store, shared by desktop windows."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

WORKSPACE_DIR = Path(os.environ.get('ASTRO_WORKSPACE_DIR', 'data/workspaces'))
TABS = ('backtest', 'charts', 'orderflow', 'live', 'markettrace', 'macro')
CONTROL_IDS = frozenset(('ofSource', 'ofSymbol', 'ofStep', 'ofInterval', 'ofMin', 'ofMax', 'ofSide',
                         'ofStart', 'ofEnd', 'ofRatio', 'ofStack', 'ofMarker',
                         'ofSessionHour', 'ofTpoMinutes', 'ofBarType', 'ofThreshold',
                         'fpMode', 'fpUnit', 'fpBars', 'fpPoc', 'fpImbalance',
                         'fpVolumePane', 'fpDeltaPane', 'fpCvdPane', 'wsLink',
                         'mtSymbol', 'mcRange'))


def validate_id(workspace_id):
    if not isinstance(workspace_id, str) or not re.fullmatch(r'[a-z0-9-]{1,64}', workspace_id):
        raise ValueError('Invalid workspace ID')
    return workspace_id


def validate_workspace(data):
    if not isinstance(data, dict):
        raise ValueError('Invalid workspace')
    name = data.get('name', '')
    group = data.get('group', '')
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise ValueError('Workspace name must contain 1–80 characters')
    if not isinstance(group, str) or len(group) > 80:
        raise ValueError('Group name must be at most 80 characters')
    tab = data.get('tab', 'backtest')
    if tab not in TABS:
        raise ValueError('Invalid workspace tab')
    order = data.get('tab_order', list(TABS))
    if not isinstance(order, list) or any(not isinstance(item, str) for item in order):
        raise ValueError('Invalid tab order')
    # Workspaces saved before later tabs existed have fewer tabs; append the
    # missing tabs in canonical order so old files keep loading unchanged.
    missing = [tab for tab in TABS if tab not in set(order)]
    if (missing and set(order) <= set(TABS)
            and len(order) + len(missing) == len(TABS)
            and missing == list(TABS)[len(TABS) - len(missing):]):
        order = list(order) + missing
    if len(order) != len(TABS) or set(order) != set(TABS):
        raise ValueError('Invalid tab order')
    controls = data.get('controls', {})
    if not isinstance(controls, dict) or set(controls) - CONTROL_IDS:
        raise ValueError('Invalid workspace controls')
    if any(not isinstance(value, str) or len(value) > 256 for value in controls.values()):
        raise ValueError('Invalid workspace control value')
    return {'name': name.strip(), 'group': group.strip(), 'tab': tab,
            'tab_order': order, 'controls': controls}


def get(workspace_id):
    path = WORKSPACE_DIR / (validate_id(workspace_id) + '.json')
    if not path.exists():
        return None
    with path.open('r', encoding='utf-8') as f:
        return validate_workspace(json.load(f))


def save(workspace_id, data):
    workspace_id = validate_id(workspace_id)
    value = validate_workspace(data)
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    path = WORKSPACE_DIR / (workspace_id + '.json')
    # Temporary file in the same directory allows an atomic replace; readers
    # never see a partially written workspace from another window.
    fd, tmp = tempfile.mkstemp(prefix='.workspace-', suffix='.tmp', dir=WORKSPACE_DIR)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return value


def list_saved():
    if not WORKSPACE_DIR.exists():
        return []
    result = []
    for path in sorted(WORKSPACE_DIR.glob('*.json'))[:1000]:
        try:
            workspace_id = validate_id(path.stem)
            item = get(workspace_id)
            if item:
                result.append({'id': workspace_id, 'name': item['name'], 'group': item['group']})
        except (ValueError, OSError, json.JSONDecodeError):
            continue
    return result


def delete(workspace_id):
    path = WORKSPACE_DIR / (validate_id(workspace_id) + '.json')
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
