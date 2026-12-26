from __future__ import annotations

from dify_plugin import Tool

from ._base import invoke_retailops_tool


class ComposeWeeklyReportTool(Tool):
    endpoint = "/tools/compose-weekly-report"
    parameter_names = ("start_date", "end_date", "country", "title")

    def _invoke(self, tool_parameters):
        yield from invoke_retailops_tool(self, self.endpoint, self.parameter_names, tool_parameters)

