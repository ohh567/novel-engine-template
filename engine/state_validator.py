"""state_validator.py — Archivist 状态更新写入前校验与 diff 预览。"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any


@dataclass
class StateValidationResult:
    errors: list[str]
    warnings: list[str]
    diff_lines: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors


def _get_path(data: dict, path: list[str]) -> Any:
    cur: Any = data
    for part in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _append_diff(diff: list[str], label: str, old: Any, new: Any) -> None:
    if old != new:
        diff.append(f"- {label}: {old!r} → {new!r}")


def validate_state_updates(
    updates: dict,
    chapter_number: int,
    characters_data: dict,
    plot_timeline: dict,
) -> StateValidationResult:
    """验证 Archivist 输出，防止状态倒退/重复/误写。"""
    errors: list[str] = []
    warnings: list[str] = []
    diff: list[str] = []

    timeline_entry = updates.get("timeline_entry")
    if timeline_entry:
        entry_chapter = timeline_entry.get("chapter")
        if entry_chapter != chapter_number:
            errors.append(f"timeline_entry.chapter={entry_chapter!r}，但当前生成章节是 {chapter_number}")

        current_chapter = plot_timeline.get("current_chapter", 0)
        if isinstance(current_chapter, int) and chapter_number < current_chapter:
            errors.append(f"当前 state_db.current_chapter={current_chapter}，拒绝用第 {chapter_number} 章回滚状态；旧章重写请用 --no-state-update")

        for ch in plot_timeline.get("recent_chapters", []):
            if ch.get("chapter") == chapter_number:
                warnings.append(f"recent_chapters 已存在第 {chapter_number} 章；继续写入会出现重复摘要")

        _append_diff(diff, "plot_timeline.current_chapter", plot_timeline.get("current_chapter"), chapter_number)
        if updates.get("current_location"):
            _append_diff(diff, "plot_timeline.current_location", plot_timeline.get("current_location"), updates["current_location"])
        diff.append(f"- recent_chapters: 追加 Ch.{chapter_number}《{timeline_entry.get('title', '')}》")
    else:
        warnings.append("Archivist 未提供 timeline_entry，summary/recent_chapters 不会更新")

    chars = characters_data.get("characters", {})
    new_char_ids = {c.get("id") for c in updates.get("new_characters", []) if isinstance(c, dict)}
    for char_id, changes in updates.get("character_updates", {}).items():
        if char_id not in chars and char_id not in new_char_ids:
            errors.append(f"character_updates 包含未知角色 `{char_id}`；新增角色应放入 new_characters")
            continue

        old_char = chars.get(char_id, {})
        if changes.get("last_appeared") and changes["last_appeared"] != f"ch{chapter_number:03d}":
            warnings.append(f"{char_id}.last_appeared={changes['last_appeared']!r}，不是当前章节 ch{chapter_number:03d}")

        if "hidden_secrets" in changes and changes["hidden_secrets"] in ({}, [], None):
            warnings.append(f"{char_id}.hidden_secrets 将被清空/置空，需人工确认")

        for key, value in changes.get("current_status", {}).items():
            old_value = _get_path(old_char, ["current_status", key])
            _append_diff(diff, f"{char_id}.current_status.{key}", old_value, value)
        if "active_goals" in changes:
            _append_diff(diff, f"{char_id}.active_goals", old_char.get("active_goals"), changes["active_goals"])
        if "last_appeared" in changes:
            _append_diff(diff, f"{char_id}.last_appeared", old_char.get("last_appeared"), changes["last_appeared"])

    existing_foreshadow_ids = {f.get("id") for f in plot_timeline.get("foreshadowing", [])}
    for change in updates.get("foreshadowing_changes", []):
        fid = change.get("id")
        action = change.get("action")
        if action == "new" and fid in existing_foreshadow_ids:
            errors.append(f"新增伏笔 ID `{fid}` 已存在")
        elif action in {"advance", "close"} and fid not in existing_foreshadow_ids:
            warnings.append(f"伏笔 `{fid}` 执行 {action}，但当前 foreshadowing 中不存在")
        diff.append(f"- foreshadowing {action}: {fid} {change.get('content') or change.get('note') or ''}".strip())

    if updates.get("combat_log"):
        diff.append("- combat_logs: 追加一条战斗日志")
    if updates.get("resource_changes"):
        diff.append("- resource_log: 追加一条资源变更记录")

    return StateValidationResult(errors=errors, warnings=warnings, diff_lines=diff)


def format_state_validation(result: StateValidationResult) -> str:
    lines: list[str] = []
    if result.errors:
        lines.append("[ERROR]")
        lines.extend(f"- {e}" for e in result.errors)
    if result.warnings:
        lines.append("[WARNING]")
        lines.extend(f"- {w}" for w in result.warnings)
    if result.diff_lines:
        lines.append("[DIFF]")
        lines.extend(result.diff_lines)
    return "\n".join(lines) if lines else "状态更新校验通过，无显著 diff"
