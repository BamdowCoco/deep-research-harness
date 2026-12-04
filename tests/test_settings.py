"""设置：掩码与「能不能跑」的判断都是纯函数，先钉住行为。"""

from app.db.models import AppSetting
from app.services.settings import is_llm_ready, mask_key


def _row(**overrides: object) -> AppSetting:
    row = AppSetting(id=1, search_provider="mock", debug_mode=False)
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def test_mask_key_keeps_only_tail() -> None:
    assert mask_key("sk-1234567890abcd") == "****abcd"
    assert mask_key("short") == "****"
    assert mask_key(None) == ""
    assert mask_key("") == ""


def test_remote_provider_requires_key() -> None:
    row = _row(llm_base_url="https://api.deepseek.com/v1", llm_model="deepseek-chat")
    assert is_llm_ready(row) is False

    row.llm_api_key = "sk-test"
    assert is_llm_ready(row) is True


def test_local_provider_without_key_is_ready() -> None:
    row = _row(llm_base_url="http://127.0.0.1:11434/v1", llm_model="qwen2.5:7b")
    assert is_llm_ready(row) is True

    localhost = _row(llm_base_url="http://localhost:8000/v1", llm_model="vllm-model")
    assert is_llm_ready(localhost) is True


def test_missing_model_is_not_ready() -> None:
    row = _row(llm_base_url="https://api.deepseek.com/v1", llm_api_key="sk-test")
    assert is_llm_ready(row) is False