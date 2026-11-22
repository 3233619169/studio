import contextlib
import io
import sys

sys.path.insert(0, "scripts")

import emotion_curve


def test_emotion_curve_uses_observed_episode_range_not_legacy_target():
    data = {"project": "curve", "target_episodes": 90}
    beats = [(1, 9.8, "开场爆点", "高压开局"), (4, 4.0, "余波", "短暂回落")]

    svg = emotion_curve.render_svg(data, beats, [1], [])
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        emotion_curve.audit(data, beats, [1])

    assert "目标 90 集" not in svg
    assert "目标 90 集" not in output.getvalue()
    assert "比例位" not in output.getvalue()
