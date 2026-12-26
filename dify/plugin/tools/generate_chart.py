from __future__ import annotations

from dify_plugin import Tool

from ._base import invoke_retailops_tool


class GenerateChartTool(Tool):
    endpoint = "/tools/generate-chart"
    parameter_names = (
        "start_date", "end_date", "chart_type", "group_by", "country",
        "exclude_cancellations", "top_k",
    )

    def _invoke(self, tool_parameters):
        yield from invoke_retailops_tool(self, self.endpoint, self.parameter_names, tool_parameters)

