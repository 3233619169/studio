# no-self-test：判据由 tests/test_segment_contract.py 覆盖
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

from studio_core.shot_contract import ANGLE_ADJ, MOVE_EN


def _text(value):
    return " ".join(str(value if value is not None else "").split())


def _number(value):
    try:
        number = Decimal(str(value))
        return format(number.normalize(), "f") if number.is_finite() else _text(value)
    except (InvalidOperation, ValueError):
        return _text(value)


def _markers(*values):
    text = " ".join(_text(value) for value in values if value)
    return re.sub(r"[（）()\s]+", "", text)


def normalized_shot(shot):
    """Canonical shared facts for studio, collected script and core context shots."""
    facts = shot.get("facts") if isinstance(shot.get("facts"), dict) else {}
    angle = _text(shot.get("angle", facts.get("angle")))
    move = _text(shot.get("move", facts.get("move")))
    dialogue = []
    for line in shot.get("lines", shot.get("dialogue", [])) or []:
        if isinstance(line, dict):
            speaker = line.get("speaker")
            markers = _markers(line.get("mark"), line.get("tone"))
            text = line.get("text", line.get("line"))
        elif isinstance(line, (list, tuple)) and len(line) == 3:
            speaker, tone, text = line
            markers = _markers(tone)
        else:
            speaker, markers, text = "", "", line
        # Dialogue offsets refer to exact Unicode text; only annotations normalize.
        dialogue.append({"speaker": _text(speaker), "markers": markers,
                         "text": str(text) if text is not None else ""})
    scene = shot.get("scene", shot.get("scene_head", shot.get("place")))
    return {
        "no": _number(shot.get("no")),
        "scene": _text(scene),
        "dur": _number(shot.get("dur", facts.get("dur"))),
        "size": _text(shot.get("size", facts.get("size_cn"))),
        "angle": ANGLE_ADJ.get(angle, angle) or "",
        "move": MOVE_EN.get(move, move),
        "action": _text(shot.get("script_action", shot.get("action"))),
        "dialogue": dialogue,
    }


def fingerprint(shots):
    """Hash ordered normalized source facts, never ordinal segment labels or creative slots."""
    payload = [normalized_shot(shot) for shot in shots]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def model_segments(model):
    """Return context segment objects in stored order without modifying the model."""
    context = model.get("_context") if isinstance(model, dict) else None
    segments = context.get("segments") if isinstance(context, dict) else None
    return [segment for segment in segments if isinstance(segment, dict)] if isinstance(segments, list) else []
