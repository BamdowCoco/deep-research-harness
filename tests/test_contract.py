"""接口契约：列表与详情的 ``steps`` 必须是数字，不能被子数组覆盖。"""

from app.api.v1.endpoints.runs import _serialize
from app.db.models import Run


def test_serialize_steps_is_count() -> None:
    run = Run(topic="t")
    run.used_steps = 3

    payload = _serialize(run)

    assert payload["steps"] == 3
    assert isinstance(payload["steps"], int)
