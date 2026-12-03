"""审批图的路由：未批准直接结束，批准才执行。"""

from app.graph.approval import route_after_approval


def test_route_executes_only_when_approved() -> None:
    assert route_after_approval({"approved": True}) == "execute"
    assert route_after_approval({"approved": False}) != "execute"
    assert route_after_approval({}) != "execute"
