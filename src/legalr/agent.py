"""ADK entrypoint exporting `root_agent` for `adk web src` and `adk run src/legalr`."""

from legalr.agents.coordinator import legal_coordinator

root_agent = legal_coordinator

__all__ = ["root_agent"]
