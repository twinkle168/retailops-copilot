from __future__ import annotations

from dify_plugin import Tool

from ._base import invoke_retailops_tool


class ComparePeriodsTool(Tool):
    endpoint = "/tools/compare-periods"
    parameter_names = (
        "current_start", "current_end", "previous_start", "previous_end",
        "country", "exclude_cancellations", "by", "top_k",
    )

    def _invoke(self, tool_parameters):
        yield from invoke_retailops_tool(self, self.endpoint, self.parameter_names, tool_parameters)

