"""Backward-compatible per-occurrence arrival settings, shared with the gateway."""
import math


def normalize_steps(waypoint_ids, steps=None):
    if not isinstance(waypoint_ids, list) or not 1 <= len(waypoint_ids) <= 20:
        raise ValueError('任务需包含1～20个步骤')
    if steps is None:
        steps = [{'waypoint_id': identity} for identity in waypoint_ids]
    if not isinstance(steps, list) or len(steps) != len(waypoint_ids):
        raise ValueError('步骤设置必须与任务点位逐一对应')
    result = []
    for identity, step in zip(waypoint_ids, steps):
        if not isinstance(step, dict) or step.get('waypoint_id') != identity:
            raise ValueError('步骤点位或顺序不匹配')
        seconds, manual = step.get('wait_s', 0), step.get('require_continue', False)
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= 3600:
            raise ValueError('到点停留需为0～3600秒的有限数字')
        if type(manual) is not bool:
            raise ValueError('人工继续必须为布尔值')
        result.append({'waypoint_id': identity, 'wait_s': float(seconds), 'require_continue': manual})
    return result
