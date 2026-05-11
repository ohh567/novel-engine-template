"""quality_gate.py — 小说章节基础质量硬检查。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


FORBIDDEN_WORDS = [
    "眉头微皱", "眼中闪过", "几分", "一丝", "一抹", "些许", "隐约", "缓缓",
    "不禁", "微微", "轻轻", "淡淡", "嘴角勾起", "心中一动", "心头一震",
    "心中暗道", "不由得", "不由自主", "终于明白了", "一切都变了", "宛若",
    "犹如", "仿佛", "他意识到", "他明白了", "从这一刻起",
]

TECH_TERMS = [
    "git log", "GitHub", "README", "buffer overflow", "CPU", "LMS", "SHA256", "哈希",
    "resonance", "theory", "Period", "Error", "import", "Backspace", "bug", "终端",
    "频谱", "滤波", "阈值", "函数", "算法", "接口", "权限", "模型", "参数", "脚本",
]

NON_TECH_CHARACTER_TERMS = [
    "git log", "GitHub", "接口", "算法", "权限", "模型", "哈希", "SHA256", "buffer overflow",
]


@dataclass
class QualityIssue:
    severity: str  # error | warning
    code: str
    message: str


def _line_no(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def has_errors(issues: list[QualityIssue]) -> bool:
    return any(i.severity == "error" for i in issues)


def check_chapter_text(text: str) -> list[QualityIssue]:
    """检查单章正文。只做可程序化的硬问题，不代替 Critic。"""
    issues: list[QualityIssue] = []
    stripped = text.strip()

    if not stripped.startswith("# 第"):
        issues.append(QualityIssue("error", "MISSING_CHAPTER_TITLE", "正文必须以 `# 第X章 标题` 开头"))

    body_len = len(re.sub(r"\s+", "", stripped))
    if body_len < 1800:
        issues.append(QualityIssue("error", "CHAPTER_TOO_SHORT", f"正文有效长度过短：{body_len} 字，疑似未完整成章"))
    elif body_len < 2800:
        issues.append(QualityIssue("warning", "CHAPTER_SHORT", f"正文有效长度偏短：{body_len} 字，建议 3000-5000 字"))

    summary_markers = ["# Ch.", "— 章节摘要", "## 摘要", "## 关键事件", "## 出场角色"]
    if any(marker in text[:800] for marker in summary_markers):
        issues.append(QualityIssue("error", "SUMMARY_MARKER_IN_BODY", "正文开头疑似混入章节摘要格式"))

    for word in FORBIDDEN_WORDS:
        idx = text.find(word)
        if idx >= 0:
            issues.append(QualityIssue("error", "FORBIDDEN_WORD", f"禁用词 `{word}` 出现在第 {_line_no(text, idx)} 行"))

    english_words = re.findall(r"[A-Za-z]{3,}", text)
    if len(english_words) > 20:
        issues.append(QualityIssue("warning", "ENGLISH_DENSITY", f"英文词数量偏高：{len(english_words)} 个"))

    term_hits = []
    for term in TECH_TERMS:
        count = text.count(term)
        if count:
            term_hits.extend([term] * count)
    if len(term_hits) > 12:
        issues.append(QualityIssue("warning", "TECH_TERM_DENSITY", f"专业词密度偏高：{len(term_hits)} 次；示例：{', '.join(sorted(set(term_hits))[:8])}"))

    # 连续技术段落：任意 12 行内专业词 >= 8 次
    lines = text.splitlines()
    for start in range(0, max(0, len(lines) - 11)):
        window = "\n".join(lines[start:start + 12])
        hits = sum(window.count(term) for term in TECH_TERMS)
        if hits >= 8:
            issues.append(QualityIssue("warning", "TECH_BLOCK", f"第 {start + 1}-{start + 12} 行专业词连续堆叠：{hits} 次"))
            break

    # 粗略检查非专业角色台词：妈/母亲附近出现明显技术词
    for m in re.finditer(r"妈|母亲", text):
        window = text[max(0, m.start() - 120):m.end() + 240]
        bad = [term for term in NON_TECH_CHARACTER_TERMS if term in window]
        if bad:
            issues.append(QualityIssue("error", "CHARACTER_KNOWLEDGE_MISMATCH", f"母亲/妈妈相关段落出现疑似认知越界术语：{', '.join(bad)}"))
            break

    return issues


def check_repo_layout(repo_root: Path) -> list[QualityIssue]:
    """检查仓库目录约定。"""
    issues: list[QualityIssue] = []
    chapters_dir = repo_root / "chapters"
    if chapters_dir.exists():
        mixed = sorted(p.name for p in chapters_dir.glob("*summary*"))
        if mixed:
            issues.append(QualityIssue("warning", "SUMMARY_IN_CHAPTERS", "chapters/ 中混入摘要文件：" + ", ".join(mixed[:10])))
    return issues


def format_issues(issues: list[QualityIssue]) -> str:
    if not issues:
        return "质量硬检查通过"
    return "\n".join(f"[{i.severity.upper()}] {i.code}: {i.message}" for i in issues)
