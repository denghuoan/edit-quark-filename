#!/usr/bin/env python3
"""夸克网盘网页端批量改名工具。"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

try:
    from playwright.sync_api import Page, sync_playwright
except ImportError:
    print("缺少依赖，请先运行：pip install playwright && playwright install chromium")
    raise SystemExit(1)


CONFIG_PATH = Path("rules.json")
QUARK_URL = "https://pan.quark.cn/"


@dataclass
class RenameItem:
    old: str
    new: str


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise SystemExit("未找到 rules.json，请复制或修改项目中的示例配置。")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def split_extension(name: str) -> tuple[str, str]:
    if name.startswith(".") or "." not in name:
        return name, ""
    stem, dot, suffix = name.rpartition(".")
    return stem, dot + suffix


def build_name(name: str, index: int, rule: dict) -> str:
    stem, extension = split_extension(name)
    target = stem if rule.get("preserve_extension", True) else name

    contains = rule.get("only_if_contains", "")
    if contains and contains not in target:
        return name

    regex = rule.get("regex", {})
    if regex.get("pattern"):
        target = re.sub(regex["pattern"], regex.get("replacement", ""), target)

    for item in rule.get("replacements", []):
        target = target.replace(item.get("from", ""), item.get("to", ""))

    target = f'{rule.get("prefix", "")}{target}{rule.get("suffix", "")}'

    numbering = rule.get("numbering", {})
    if numbering.get("enabled"):
        number = numbering.get("start", 1) + index
        width = numbering.get("width", 3)
        separator = numbering.get("separator", "_")
        formatted = str(number).zfill(width)
        if numbering.get("position", "prefix") == "suffix":
            target = f"{target}{separator}{formatted}"
        else:
            target = f"{formatted}{separator}{target}"

    target = target.strip()
    if not target:
        raise ValueError(f"规则会让文件名变为空：{name}")
    return target + extension if rule.get("preserve_extension", True) else target


def collect_names(page: Page, selectors: dict) -> list[str]:
    locator = page.locator(selectors["file_name"])
    locator.first.wait_for(state="visible", timeout=30_000)
    names = [text.strip() for text in locator.all_inner_texts() if text.strip()]
    return list(dict.fromkeys(names))


def make_plan(names: list[str], rule: dict) -> list[RenameItem]:
    plan = []
    for index, old in enumerate(names):
        new = build_name(old, index, rule)
        if new != old:
            plan.append(RenameItem(old, new))
    new_names = [item.new for item in plan]
    if len(new_names) != len(set(new_names)):
        raise ValueError("规则产生了重复的新文件名，请调整规则。")
    return plan


def show_plan(plan: list[RenameItem]) -> None:
    print(f"\n共发现 {len(plan)} 个需要改名的项目：\n")
    for number, item in enumerate(plan):
        print(f"{number:>3}. {item.old}  ->  {item.new}")


def choose_start_index(plan: list[RenameItem]) -> int:
    """让用户选择从哪个从 0 开始的任务索引执行。"""
    max_index = len(plan) - 1
    while True:
        value = input(
            f"请选择从第几个任务开始执行（0-{max_index}，直接回车从 0 开始）："
        ).strip()
        if value == "":
            return 0
        try:
            start_index = int(value)
        except ValueError:
            print("请输入有效的整数索引。")
            continue
        if 0 <= start_index <= max_index:
            return start_index
        print(f"索引超出范围，请输入 0 到 {max_index}。")


def reset_list_position(page: Page) -> None:
    """尽量把当前文件列表滚回顶部。"""
    page.keyboard.press("Home")
    page.mouse.wheel(0, -100_000)
    page.wait_for_timeout(800)


def find_row_with_scroll(
    page: Page,
    file_name: str,
    selectors: dict,
    max_rounds: int = 40,
):
    """在虚拟滚动列表中逐屏查找指定文件。"""
    reset_list_position(page)

    for _ in range(max_rounds):
        rows = page.locator(selectors["file_row"])
        for index in range(rows.count()):
            row = rows.nth(index)
            try:
                text = row.inner_text(timeout=1_500).strip()
            except Exception:
                continue

            # 一行中可能还包含大小、日期等信息，因此使用包含判断。
            if file_name in text:
                row.scroll_into_view_if_needed(timeout=3_000)
                row.wait_for(state="visible", timeout=3_000)
                return row

        page.mouse.wheel(0, 1_200)
        page.wait_for_timeout(450)

    raise TimeoutError(f"滚动后仍未找到文件行：{file_name}")


def checked_editor_value(editor, item: RenameItem) -> str:
    """核对重命名输入框内容，并返回应写入的新名称。"""
    current_value = editor.input_value(timeout=2_000).strip()
    old_stem, old_extension = split_extension(item.old)
    new_stem, new_extension = split_extension(item.new)

    if current_value == item.old:
        return item.new

    # 部分网盘页面会把扩展名放在输入框外单独显示。
    if old_extension and current_value == old_stem:
        if new_extension != old_extension:
            raise RuntimeError(
                "重命名输入框不包含扩展名，但新旧扩展名不一致，已停止填写"
            )
        return new_stem

    raise RuntimeError(
        "安全核对失败，已停止填写："
        f"任务原名为 {item.old!r}，输入框实际内容为 {current_value!r}"
    )


def rename_one(page: Page, item: RenameItem, selectors: dict) -> None:
    last_error = None

    for attempt in range(2):
        try:
            row = find_row_with_scroll(page, item.old, selectors)
            row.click(button="right", timeout=3_000)

            rename_menu = page.locator(selectors["rename_menu"]).last
            rename_menu.wait_for(state="visible", timeout=3_000)
            rename_menu.click(timeout=3_000)

            editor = page.locator(selectors["rename_input"]).last
            editor.wait_for(state="visible", timeout=2_000)
            new_value = checked_editor_value(editor, item)
            editor.fill(new_value)

            editor.press("Enter")
            page.wait_for_timeout(1_200)
            return
        except Exception as error:
            last_error = error
            page.keyboard.press("Escape")
            page.wait_for_timeout(800 * (attempt + 1))

    raise RuntimeError(f"重试 2 次后仍无法改名：{last_error}")


def execute_plan(page: Page, plan: list[RenameItem], config: dict) -> list[RenameItem]:
    """执行给定的改名任务，并返回仍然失败的任务。"""
    selectors = config["selectors"]
    reset_list_position(page)
    failures = []
    failure_details = []
    for index, item in enumerate(plan, 1):
        try:
            rename_one(page, item, selectors)
            print(f"[{index}/{len(plan)}] 成功：{item.old} -> {item.new}")
        except Exception as error:
            failures.append(item)
            failure_details.append(
                {"old": item.old, "new": item.new, "error": str(error)}
            )
            print(f"[{index}/{len(plan)}] 失败：{item.old}")
        time.sleep(config.get("interval_seconds", 0.5))

    Path("rename_failures.json").write_text(
        json.dumps(failure_details, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n执行完成：成功 {len(plan) - len(failures)}，失败 {len(failures)}。")
    return failures


def execute_round(page: Page) -> list[RenameItem]:
    """重新读取配置和当前文件夹，预览并执行一轮改名。"""
    config = load_config()
    selectors = config["selectors"]

    reset_list_position(page)
    names = collect_names(page, selectors)
    plan = make_plan(names, config["rule"])
    show_plan(plan)
    if not plan:
        print("没有需要修改的文件名。")
        return []

    if input("\n请确认以上修改前后的名称，确认执行请输入 YES：").strip() != "YES":
        print("已取消本轮执行，没有修改任何文件。")
        return []

    start_index = choose_start_index(plan)
    selected_plan = plan[start_index:]
    print(f"将从索引 {start_index} 开始，共执行 {len(selected_plan)} 个任务。")
    return execute_plan(page, selected_plan, config)


def retry_failures(page: Page, failures: list[RenameItem]) -> list[RenameItem]:
    """预览并重试上一轮失败的任务。"""
    if not failures:
        print("当前没有执行失败的任务可以重试。")
        return []

    print("\n以下是即将重试的失败任务：")
    show_plan(failures)
    if input("\n请确认以上修改前后的名称，确认重试请输入 YES：").strip() != "YES":
        print("已取消重试。")
        return failures

    start_index = choose_start_index(failures)
    selected_failures = failures[start_index:]
    print(f"将从索引 {start_index} 开始，共重试 {len(selected_failures)} 个任务。")
    return execute_plan(page, selected_failures, load_config())


def main() -> None:
    config = load_config()
    profile = str(Path(config.get("browser_profile", ".browser-profile")).resolve())

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            profile,
            headless=False,
            channel=config.get("browser_channel") or None,
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(config.get("url", QUARK_URL), wait_until="domcontentloaded")
        input("请在浏览器中登录并打开目标文件夹，然后回到这里按回车继续……")

        failures = execute_round(page)
        while True:
            choice = input(
                "\n请选择下一步：\n"
                "1. 按回车关闭浏览器\n"
                "2. 输入 2 重新执行一次\n"
                "3. 输入 3 重试执行失败的任务\n"
                "请选择："
            ).strip()
            if choice == "3":
                failures = retry_failures(page, failures)
                continue

            if choice != "2":
                break

            input(
                "请在浏览器中打开要处理的文件夹；如需更改规则，也可先修改 "
                "rules.json。准备好后按回车重新预览……"
            )
            failures = execute_round(page)

        context.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n已停止。")
        sys.exit(130)
