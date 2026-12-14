"""LLM call errors."""



class LlmError(RuntimeError):
    """模型调用失败基类。"""


class LlmUnavailable(LlmError):
    """网络超时、限频或服务不可用。"""


class LlmInvalidResponse(LlmError):
    """模型返回结构不合法。"""
