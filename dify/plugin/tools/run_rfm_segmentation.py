from __future__ import annotations

from dify_plugin import Tool

from ._base import invoke_retailops_tool


class RunRfmSegmentationTool(Tool):
    endpoint = "/tools/run-rfm"
    parameter_names = ("segment", "country", "top_k", "model")

    def _invoke(self, tool_parameters):
        yield from invoke_retailops_tool(self, self.endpoint, self.parameter_names, tool_parameters)

