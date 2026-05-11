"""
agent_callers.py — 多 Agent API 调用模块

职责：
  1. Writer: 生成/修改章节正文
  2. Critic: 评审初稿，返回结构化 JSON 评分
  3. Archivist: 从定稿中提取状态变更，返回 JSON 更新指令

所有 Agent 使用 OpenAI 兼容 API（支持 OpenAI / DeepSeek / 本地模型等）。
"""

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from openai import OpenAI, APITimeoutError, APIError


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

# 从环境变量读取 API 配置
API_KEY = os.environ.get("OPENAI_API_KEY", "")
BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
MODEL = os.environ.get("NOVEL_ENGINE_MODEL", "gpt-4o")

# 超时和重试
API_TIMEOUT = 120  # 秒
MAX_API_RETRIES = 2  # API 调用本身的重试次数


def _get_client() -> OpenAI:
    """创建 OpenAI 客户端。"""
    return OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=API_TIMEOUT)


def _call_llm(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.7,
    max_tokens: int = 8000,
    json_mode: bool = False,
) -> str:
    """
    底层 LLM 调用封装。带重试和错误处理。

    参数:
        system_prompt: 系统提示词
        user_prompt: 用户提示词
        temperature: 温度
        max_tokens: 最大输出 token
        json_mode: 是否要求 JSON 输出

    返回:
        模型输出文本

    异常:
        RuntimeError: API 调用失败且重试耗尽
    """
    client = _get_client()
    kwargs = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    last_error = None
    for attempt in range(MAX_API_RETRIES + 1):
        try:
            response = client.chat.completions.create(**kwargs)
            content = response.choices[0].message.content
            if not content:
                raise RuntimeError("模型返回空内容")
            return content.strip()
        except APITimeoutError as e:
            last_error = e
            wait = 2 ** attempt
            print(f"  [api] 超时，{wait}s 后重试 ({attempt+1}/{MAX_API_RETRIES+1})")
            time.sleep(wait)
        except APIError as e:
            last_error = e
            if e.status_code == 429:  # Rate limit
                wait = 5 * (attempt + 1)
                print(f"  [api] 限速，{wait}s 后重试")
                time.sleep(wait)
            else:
                raise RuntimeError(f"API 错误 ({e.status_code}): {e.message}")
        except Exception as e:
            raise RuntimeError(f"API 调用异常: {e}")

    raise RuntimeError(f"API 调用失败，已重试 {MAX_API_RETRIES} 次: {last_error}")


# ---------------------------------------------------------------------------
# JSON 解析辅助
# ---------------------------------------------------------------------------

def _parse_json_response(raw: str) -> dict:
    """
    从模型输出中提取 JSON。

    处理情况：
      1. 纯 JSON → 直接解析
      2. JSON 包在 ```json ... ``` 中 → 提取后解析
      3. JSON 夹在其他文本中 → 尝试找 { ... } 块

    异常:
        ValueError: 无法提取有效 JSON
    """
    # 情况1：直接解析
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # 情况2：从代码块中提取
    code_block_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", raw, re.DOTALL)
    if code_block_match:
        try:
            return json.loads(code_block_match.group(1).strip())
        except json.JSONDecodeError:
            pass

    # 情况3：找最外层的 { ... }
    brace_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if brace_match:
        try:
            return json.loads(brace_match.group(0))
        except json.JSONDecodeError:
            pass

    raise ValueError(f"无法从模型输出中提取 JSON:\n{raw[:500]}...")


# ---------------------------------------------------------------------------
# Agent 调用结果
# ---------------------------------------------------------------------------

@dataclass
class WriterResult:
    text: str  # 正文内容


@dataclass
class PatchRevisionResult:
    text: str
    patches_applied: int
    needs_full_rewrite: bool
    raw_json: dict


@dataclass
class DirectorResult:
    plan: dict
    raw_json: dict


@dataclass
class CriticResult:
    score: int
    passed: bool
    breakdown: dict
    strengths: list[Any]
    red_flags: list[Any]
    weaknesses: list[Any]
    actionable_feedback: list[Any]
    ai_flags: list[Any]
    raw_json: dict


@dataclass
class ArchivistResult:
    character_updates: dict
    new_characters: list
    timeline_entry: Optional[dict]
    foreshadowing_changes: list
    combat_log: Optional[dict] = None
    resource_changes: Optional[dict] = None
    raw_json: dict = None


# ---------------------------------------------------------------------------
# Prompt 文件加载
# ---------------------------------------------------------------------------

AGENTS_DIR = Path(__file__).parent.parent / "agents"


def _load_agent_prompt(name: str) -> str:
    """从 agents/{name}.md 读取 Agent 系统提示，避免代码和文档两套规则不同步。"""
    path = AGENTS_DIR / f"{name}.md"
    try:
        content = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as e:
        raise RuntimeError(f"缺少 Agent prompt 文件: {path}") from e
    if not content:
        raise RuntimeError(f"Agent prompt 文件为空: {path}")
    return content


# ---------------------------------------------------------------------------
# Director Agent
# ---------------------------------------------------------------------------

def call_director(context: str, outline: str) -> DirectorResult:
    """调用 Director Agent 生成章节戏剧设计。"""
    user_prompt = f"## 上下文\n\n{context}\n\n## 章节大纲\n\n{outline}"
    print("  [director] 设计章节戏剧结构中...")
    raw = _call_llm(
        system_prompt=_load_agent_prompt("director"),
        user_prompt=user_prompt,
        temperature=0.4,
        max_tokens=3000,
        json_mode=True,
    )
    try:
        data = _parse_json_response(raw)
    except ValueError:
        print("  [director] ⚠️ JSON 解析失败，重试...")
        raw = _call_llm(
            system_prompt=_load_agent_prompt("director") + "\n\n请务必输出合法 JSON。",
            user_prompt=user_prompt,
            temperature=0.2,
            max_tokens=3000,
            json_mode=False,
        )
        data = _parse_json_response(raw)

    print(f"  [director] 核心事件: {data.get('core_event', '未提供')}")
    return DirectorResult(plan=data, raw_json=data)


# ---------------------------------------------------------------------------
# Writer Agent
# ---------------------------------------------------------------------------

WRITER_REVISE_SUFFIX = """

---
## 上一版正文

{previous_draft}

---
## Critic 的评审反馈

{feedback}

---
## 修订要求

请基于“上一版正文”精准修订，而不是重新抽卡写一章。
- 保留已经有效的场景、情绪和细节
- 只重写 Critic 指出的问题段落，必要时局部调整前后衔接
- 不得改变章节核心事件、主角关键选择、结尾钩子
- 不得新增大纲外重大设定
- 输出修改后的完整正文（不要加解释）
"""


def _apply_text_patches(previous_draft: str, patches: list[dict]) -> tuple[str, int]:
    """按顺序应用模型返回的精确文本替换 patch。old 必须唯一匹配。"""
    revised = previous_draft
    applied = 0
    for idx, item in enumerate(patches, start=1):
        old = str(item.get("old", ""))
        new = str(item.get("new", ""))
        if not old or not new:
            raise ValueError(f"patch #{idx} 缺少 old/new")
        count = revised.count(old)
        if count != 1:
            raise ValueError(f"patch #{idx} old 匹配次数={count}，需要唯一匹配")
        revised = revised.replace(old, new, 1)
        applied += 1
    return revised, applied


def call_patch_reviser(
    outline: str,
    previous_draft: str,
    feedback: str,
    director_plan: Optional[dict] = None,
) -> PatchRevisionResult:
    """调用 Patch Reviser 生成并应用局部文本 patch；失败由调用方回退完整修订。"""
    user_prompt = f"## 章节大纲\n\n{outline}"
    if director_plan:
        user_prompt += "\n\n## Director 章节设计\n\n" + json.dumps(director_plan, ensure_ascii=False, indent=2)
    user_prompt += f"\n\n## 上一版正文\n\n{previous_draft}\n\n## Critic 反馈\n\n{feedback}"

    print("  [patch-reviser] 生成局部修订 patch 中...")
    raw = _call_llm(
        system_prompt=_load_agent_prompt("patch_reviser"),
        user_prompt=user_prompt,
        temperature=0.25,
        max_tokens=5000,
        json_mode=True,
    )
    try:
        data = _parse_json_response(raw)
    except ValueError:
        print("  [patch-reviser] ⚠️ JSON 解析失败，重试...")
        raw = _call_llm(
            system_prompt=_load_agent_prompt("patch_reviser") + "\n\n请务必输出合法 JSON。",
            user_prompt=user_prompt,
            temperature=0.1,
            max_tokens=5000,
            json_mode=False,
        )
        data = _parse_json_response(raw)

    needs_full_rewrite = bool(data.get("needs_full_rewrite"))
    patches = data.get("patches", []) or []
    if needs_full_rewrite:
        print("  [patch-reviser] 建议完整重写，回退 Writer 完整修订")
        return PatchRevisionResult(previous_draft, 0, True, data)
    if not isinstance(patches, list) or not patches:
        raise ValueError("Patch Reviser 未返回可应用 patches")
    revised, applied = _apply_text_patches(previous_draft, patches[:8])
    print(f"  [patch-reviser] 已应用 {applied} 个局部 patch，{len(revised)} 字符")
    return PatchRevisionResult(revised, applied, False, data)


def call_writer(
    context: str,
    outline: str,
    director_plan: Optional[dict] = None,
    revision_feedback: Optional[str] = None,
    previous_draft: Optional[str] = None,
) -> WriterResult:
    """
    调用 Writer Agent 生成或修改章节。

    参数:
        context: 上下文包（build_context 的输出）
        outline: 章节大纲
        director_plan: Director 输出的章节戏剧设计
        revision_feedback: 如果是修改轮次，传入 Critic 的反馈
        previous_draft: 修改轮次必须传入上一版正文，避免重新抽卡

    返回:
        WriterResult 包含生成的正文
    """
    user_prompt = f"## 上下文\n\n{context}\n\n## 章节大纲\n\n{outline}"

    if director_plan:
        user_prompt += "\n\n## Director 章节设计\n\n" + json.dumps(director_plan, ensure_ascii=False, indent=2)

    if revision_feedback:
        user_prompt += WRITER_REVISE_SUFFIX.format(
            previous_draft=previous_draft or "（缺少上一版正文；请尽量按反馈保持章节核心不变）",
            feedback=revision_feedback,
        )

    print("  [writer] 生成中..." if not revision_feedback else "  [writer] 精准修订中...")
    raw = _call_llm(
        system_prompt=_load_agent_prompt("writer"),
        user_prompt=user_prompt,
        temperature=0.8 if not revision_feedback else 0.55,
        max_tokens=10000,
    )
    print(f"  [writer] 完成，{len(raw)} 字符")
    return WriterResult(text=raw)


# ---------------------------------------------------------------------------
# Critic Agent
# ---------------------------------------------------------------------------


def call_critic(outline: str, draft: str) -> CriticResult:
    """
    调用 Critic Agent 评审初稿。

    参数:
        outline: 章节大纲
        draft: Writer 生成的初稿

    返回:
        CriticResult 包含评分和反馈

    异常:
        ValueError: Critic 返回的 JSON 无法解析
    """
    user_prompt = f"## 章节大纲\n\n{outline}\n\n## 章节草稿\n\n{draft}"

    print("  [critic] 评审中...")
    raw = _call_llm(
        system_prompt=_load_agent_prompt("critic"),
        user_prompt=user_prompt,
        temperature=0.3,  # 评审需要稳定
        max_tokens=3000,
        json_mode=True,
    )

    try:
        data = _parse_json_response(raw)
    except ValueError as e:
        print(f"  [critic] ⚠️ JSON 解析失败，尝试非 JSON 模式重试")
        # 重试一次，不用 json_mode
        raw = _call_llm(
            system_prompt=_load_agent_prompt("critic") + "\n\n请务必输出合法 JSON。",
            user_prompt=user_prompt,
            temperature=0.2,
            max_tokens=3000,
            json_mode=False,
        )
        data = _parse_json_response(raw)

    score = int(data.get("score", 0))
    result = CriticResult(
        score=score,
        passed=score >= 8,
        breakdown=data.get("breakdown", {}),
        strengths=data.get("strengths", []),
        red_flags=data.get("red_flags", []),
        weaknesses=data.get("weaknesses", []),
        actionable_feedback=data.get("actionable_feedback", []),
        ai_flags=data.get("ai_flags", []),
        raw_json=data,
    )
    print(f"  [critic] 评分: {score}/10 {'✅ 通过' if result.passed else '❌ 需修改'}")
    if result.weaknesses:
        for w in result.weaknesses[:2]:
            print(f"    - {w}")
    return result


# ---------------------------------------------------------------------------
# Archivist Agent
# ---------------------------------------------------------------------------


def call_archivist(final_text: str, current_characters: dict, evidence_text: Optional[str] = None) -> ArchivistResult:
    """
    调用 Archivist Agent 提取状态变更。

    参数:
        final_text: 定稿正文（用于兼容；优先传 evidence_text 以减少输入）
        current_characters: 当前 characters.json 数据
        evidence_text: 从定稿中抽出的证据段落/摘要，避免整章输入

    返回:
        ArchivistResult 包含状态更新指令

    异常:
        ValueError: Archivist 返回的 JSON 无法解析
    """
    # 简化角色数据，只传必要信息
    chars_summary = {}
    for cid, cdata in current_characters.get("characters", {}).items():
        chars_summary[cid] = {
            "name": cdata.get("name"),
            "current_status": cdata.get("current_status"),
            "active_goals": cdata.get("active_goals"),
            "last_appeared": cdata.get("last_appeared"),
        }

    chapter_evidence = evidence_text or final_text
    user_prompt = (
        f"## 定稿章节证据\n\n{chapter_evidence}\n\n"
        f"## 当前角色状态\n\n{json.dumps(chars_summary, ensure_ascii=False, indent=2)}"
    )

    print("  [archivist] 提取状态变更中...")
    raw = _call_llm(
        system_prompt=_load_agent_prompt("archivist"),
        user_prompt=user_prompt,
        temperature=0.2,  # 档案员需要精确
        max_tokens=3000,
        json_mode=True,
    )

    try:
        data = _parse_json_response(raw)
    except ValueError:
        print("  [archivist] ⚠️ JSON 解析失败，重试...")
        raw = _call_llm(
            system_prompt=_load_agent_prompt("archivist") + "\n\n请务必输出合法 JSON。",
            user_prompt=user_prompt,
            temperature=0.1,
            max_tokens=3000,
            json_mode=False,
        )
        data = _parse_json_response(raw)

    result = ArchivistResult(
        character_updates=data.get("character_updates", {}),
        new_characters=data.get("new_characters", []),
        timeline_entry=data.get("timeline_entry"),
        foreshadowing_changes=data.get("foreshadowing_changes", []),
        combat_log=data.get("combat_log"),
        resource_changes=data.get("resource_changes"),
        raw_json=data,
    )
    print(f"  [archivist] 完成，{len(result.character_updates)} 个角色更新, "
          f"{len(result.foreshadowing_changes)} 个伏笔变更")
    return result


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== agent_callers 模块测试 ===")
    print(f"API: {BASE_URL}")
    print(f"Model: {MODEL}")
    print(f"Key: {'已设置' if API_KEY else '❌ 未设置 OPENAI_API_KEY'}")

    if not API_KEY:
        print("\n请设置环境变量后重试：")
        print("  export OPENAI_API_KEY='your-key'")
        print("  export OPENAI_BASE_URL='https://api.openai.com/v1'")
        print("  export NOVEL_ENGINE_MODEL='gpt-4o'")
    else:
        # 简单测试 Critic
        try:
            result = call_critic(
                outline="测试大纲：林晨在森林中探索",
                draft="# 测试\n\n林晨走在森林里。树很紫。他觉得很饿。",
            )
            print(f"\n测试结果: {result.raw_json}")
        except Exception as e:
            print(f"测试失败: {e}")
