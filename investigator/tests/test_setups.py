"""One agent version differs from another only in what it is told and given."""

from app import tools
from app.tools import Investigation
from tests.fakes import ALERT, AS_OF, FakeSource


def test_a_tool_the_agent_was_not_offered_is_refused():
    offered = [tool for tool in tools.TOOLS if tool.name != "find_traces"]
    source = FakeSource()
    outcome = tools.run(
        Investigation(source, ALERT, AS_OF),
        "find_traces",
        {"service": "orders"},
        offered,
    )
    assert outcome.error and source.asked == []
