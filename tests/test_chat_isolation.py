from threading import Event
from atlas.security.approvals import ApprovalManager


def test_objective_grant_covers_tools_but_not_the_next_request():
    manager = ApprovalManager()
    requests = []
    def allow(event):
        if event["type"] == "approval_requested":
            requests.append(event)
            assert manager.resolve(event["id"], True, remember=True)
    scope = "1:task-a:/project"
    assert manager.request("run_shell", {}, allow, Event(), scope=scope)
    assert manager.request("run_python", {}, allow, Event(), scope=scope)
    assert manager.request("write_file", {}, allow, Event(), scope=scope)
    assert manager.request("rea_inspect", {}, allow, Event(), scope=scope)
    assert len(requests) == 1
    manager.revoke_scope(scope)
    assert manager.request("run_shell", {}, allow, Event(), scope="1:task-b:/project")
    assert manager.request("run_shell", {}, allow, Event(), scope="2:task-c:/project")
    assert len(requests) == 3
    manager.revoke()
    assert manager.request("run_shell", {}, allow, Event(), scope="1:task-b:/project")
    assert len(requests) == 4
    cancelled = Event(); cancelled.set()
    assert not manager.request("run_shell", {}, allow, cancelled, scope="1:task-b:/project")


def test_denial_never_grants_conversation_access():
    manager = ApprovalManager()
    requests = []
    def deny(event):
        if event["type"] == "approval_requested":
            requests.append(event)
            manager.resolve(event["id"], False, remember=True)
    for _ in range(2):
        assert not manager.request("run_shell", {}, deny, Event(), scope="1:/project")
    assert len(requests) == 2
