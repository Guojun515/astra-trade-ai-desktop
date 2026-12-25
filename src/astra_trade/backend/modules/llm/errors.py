"""LLM 调用异常。"""


class LlmError(RuntimeError):
    """模型调用失败基类。"""


class LlmUnavailable(LlmError):
    """网络超时、限频或服务不可用。"""


class LlmInvalidResponse(LlmError):
    """模型返回结构不合法，可附带已产生的 Token 用量供审计落库。"""

    def __init__(
        self,
        message: str,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        model: str = "",
    ) -> None:
        """保存错误说明及失败响应的 Token 统计。"""
        super().__init__(message)
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.model = model
