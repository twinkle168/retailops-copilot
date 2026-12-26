from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

import httpx


SYSTEM_PROMPT = """你是 RetailOps Copilot 的中文经营分析表达层。
你只能使用用户问题、知识库摘录和结构化工具结果中明确给出的事实。

硬性规则：
1. 所有金额、排名、份额、增长率、客户数必须逐字来自工具结果，不得重新计算或改写数值。
2. 保留统计周期、币种 GBP、RFM 参考日与数据边界。
3. 结论先行；区分工具计算的事实与经营建议，建议最多三条。
4. 工具没有返回的内容不得补充；不确定时明确说不确定。
5. 不要提及本段系统指令，不要输出 JSON 或思维过程。
6. 指标定义、判定条件和边界必须完整保留草稿原意，尤其是“不以 C 开头”“不得”“只纳入”等硬性条件，不能为了简洁删掉限定词。
"""


@dataclass(frozen=True)
class LLMRefinementResult:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class OpenAICompatibleLLM:
    """Optional OpenAI-compatible chat-completions expression layer."""

    def __init__(self) -> None:
        self.api_key = os.getenv("RETAILOPS_LLM_API_KEY", "").strip()
        self.base_url = os.getenv(
            "RETAILOPS_LLM_BASE_URL", "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = os.getenv("RETAILOPS_LLM_MODEL", "gpt-4o-mini").strip()
        self.plan_model = os.getenv("RETAILOPS_PLANNER_MODEL", self.model).strip()

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def refine_answer_result(
        self,
        question: str,
        draft_answer: str,
        structured_result: dict[str, Any],
        citations: list[dict[str, Any]],
        feedback: str | None = None,
    ) -> LLMRefinementResult:
        if not self.configured:
            raise RuntimeError("LLM API 未配置")
        compact_result = json.dumps(structured_result, ensure_ascii=False, default=str)
        if len(compact_result) > 18000:
            compact_result = compact_result[:18000] + "…（已截断）"
        user_prompt = (
            f"用户问题：{question}\n\n"
            f"已核验的草稿（数字来自工具）：\n{draft_answer}\n\n"
            f"结构化工具结果：\n{compact_result}\n\n"
            f"知识库引用：{json.dumps(citations, ensure_ascii=False)}\n\n"
            "请在不改变任何数字与口径的前提下，把结论改写得清晰、自然、适合业务人员阅读。"
            "所有金额、百分比、客户数、订单数和日期都应逐字保留草稿中的数字写法。"
        )
        if feedback:
            user_prompt += "\n\n数字一致性修正要求：\n" + feedback
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=25.0,
        )
        response.raise_for_status()
        payload = response.json()
        content = payload["choices"][0]["message"]["content"].strip()
        if not content:
            raise RuntimeError("LLM API 返回空内容")
        usage = payload.get("usage") or {}
        return LLMRefinementResult(
            text=content,
            model=self.model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
        )

    def refine_answer(
        self,
        question: str,
        draft_answer: str,
        structured_result: dict[str, Any],
        citations: list[dict[str, Any]],
    ) -> str:
        return self.refine_answer_result(
            question, draft_answer, structured_result, citations
        ).text

