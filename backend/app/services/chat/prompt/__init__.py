"""读取、检查并拼装聊天助手的静态提示词。

提示词文件在 app/prompts/chat/modules/{模块}/，改版记录在 records/，当前版本与各文件哈希记在根上的
versions.lock.json（按版本名登记，和文件放在哪个文件夹无关）。
锁文件由维护 Skill（$chat-prompt-maintenance）通过本模块的命令行更新，不手写：

    .venv/bin/python -m app.services.chat.prompt check
    .venv/bin/python -m app.services.chat.prompt lock [--active chat_role_v2 ...]

check 列出所有问题；lock 登记新版本文件、可切换当前版本，拒绝改写已登记版本的哈希。
"""

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CHAT_DIR = Path(__file__).resolve().parents[3] / "prompts" / "chat"
LOCK_NAME = "versions.lock.json"
CHANGELOG_NAME = "CHANGELOG.md"
MODULES_DIR = "modules"  # modules/{模块}/chat_{模块}_v{n}.md
RECORDS_DIR = "records"  # CHANGELOG.md、issues.md
EVAL_DIR = "eval"  # eval_cases.md、snapshots/
# 拼装顺序固定；每个模块在 active 里恰好一个版本。
MODULES = ("role", "sources", "odds", "method", "knowledge", "output")
# 可选附加块：不进静态提示词，只在使用该能力的请求里追加（后台推演、Agent 模式的工具规则）。
ADDONS = ("analyst", "agent")
_FILE = re.compile(r"^chat_([a-z]+)_v(\d+)\.md$")


class ChatPromptError(Exception):
    pass


@dataclass(frozen=True)
class ChatPrompt:
    versions: tuple[str, ...]
    text: str
    sha256: str
    locked: bool  # False 表示文件和锁文件对不上，日志里的哈希是实际内容的哈希


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ChatPromptError(f"{path.name}：不是 UTF-8 文本，文件可能已经损坏") from exc
    except IsADirectoryError as exc:
        raise ChatPromptError(f"{path.name}：这里应该是提示词文件，现在是个目录") from exc


def version_path(directory: Path, stem: str) -> Path:
    """版本文件的位置；模块名取自版本名，例如 chat_method_v7 → modules/method/。"""
    match = _FILE.match(f"{stem}.md")
    module = match.group(1) if match else "_unknown"
    return directory / MODULES_DIR / module / f"{stem}.md"


def _prompt_files(directory: Path) -> dict[str, Path]:
    found = sorted((directory / MODULES_DIR).glob("*/chat_*.md"))
    return {p.stem: p for p in found if _FILE.match(p.name)}


def _load_lock(directory: Path) -> dict:
    path = directory / LOCK_NAME
    if not path.exists():
        raise ChatPromptError(f"缺少 {LOCK_NAME}，请运行 $chat-prompt-maintenance 生成")
    try:
        lock = json.loads(_read(path))
    except json.JSONDecodeError as exc:
        raise ChatPromptError(f"{LOCK_NAME} 不是合法 JSON：{exc}") from exc
    if not isinstance(lock, dict) or not isinstance(lock.get("active"), list) or not isinstance(lock.get("files"), dict):
        raise ChatPromptError(f"{LOCK_NAME} 缺少 active 或 files")
    return lock


def _check_active(active: list) -> list[str]:
    modules = [_FILE.match(f"{v}.md").group(1) if isinstance(v, str) and _FILE.match(f"{v}.md") else None for v in active]
    if modules != list(MODULES):
        return [f"active 必须按 {' → '.join(MODULES)} 的顺序各列一个版本，当前是 {active}"]
    return []


def _check_addons(addons: dict, files: dict, *, complete: bool = True) -> list[str]:
    """附加块必须登记，并且版本名和块名对得上；单独取一个块时只检查它自己。"""
    problems = ([f"{LOCK_NAME} 缺少附加块 {name}，请运行 $chat-prompt-maintenance"
                 for name in ADDONS if name not in addons] if complete else [])
    for name, version in addons.items():
        if name not in ADDONS:
            problems.append(f"addons 里的 {name} 不是可选附加块（只有 {'、'.join(ADDONS)}）")
        elif not isinstance(version, str) or version not in files:
            problems.append(f"addons.{name} 指向的 {version} 没有登记在 files 中")
        elif _FILE.match(f"{version}.md").group(1) != name:
            problems.append(f"addons.{name} 必须是 chat_{name}_v{{数字}} 版本，当前是 {version}")
    return problems


def assemble(directory: Path, versions: list[str]) -> str:
    parts = [_read(version_path(directory, v)).strip() for v in versions]
    return "\n\n".join(parts) + "\n"


def _check_layout(directory: Path) -> list[str]:
    """版本文件必须放在 modules/{模块}/ 下，文件名必须是 chat_{模块}_v{数字}.md。"""
    problems = []
    modules_dir = directory / MODULES_DIR
    for stray in sorted(p.name for p in modules_dir.glob("*/*.md") if p.name.startswith("chat_") and not _FILE.match(p.name)):
        problems.append(f"{stray}：文件名应为 chat_{{模块}}_v{{数字}}.md")
    for loose in sorted(p.name for p in directory.glob("chat_*.md")):
        problems.append(f"{loose}：版本文件应放在 {MODULES_DIR}/{{模块}}/ 下，不能放在根目录")
    return problems


def _check_file(stem: str, path: Path, registered: dict) -> list[str]:
    """单个版本文件的首行、归属和登记状态。"""
    problems = []
    try:
        first = _read(path).splitlines()[:1]
    except ChatPromptError as exc:
        problems.append(str(exc))
    else:
        if first != [f"# {stem}"]:
            problems.append(f"{path.name}：第一行必须是 `# {stem}`")
    module = _FILE.match(path.name).group(1)
    if module not in MODULES + ADDONS:
        problems.append(f"{path.name}：模块名不在 {MODULES + ADDONS} 中")
    elif path.parent.name != module:
        problems.append(f"{path.name}：应放在 {MODULES_DIR}/{module}/，现在在 {MODULES_DIR}/{path.parent.name}/")
    if stem not in registered:
        problems.append(f"{path.name}：未登记到 {LOCK_NAME}，请运行 $chat-prompt-maintenance 记录改版")
    return problems


def _changelog_headings(directory: Path) -> tuple[set[str], list[str]]:
    path = directory / RECORDS_DIR / CHANGELOG_NAME
    try:
        text = _read(path) if path.is_file() else ""
    except ChatPromptError as exc:
        return set(), [str(exc)]
    return set(re.findall(r"^### (chat_[a-z]+_v\d+)", text, re.M)), []


def _check_registered(directory: Path, entries: dict, headings: set[str]) -> list[str]:
    """锁文件登记过的版本：文件还在、内容没变、CHANGELOG 有记录。"""
    problems = []
    for stem, entry in entries.items():
        path = version_path(directory, stem)
        if not path.exists():
            problems.append(f"{stem}.md：锁文件里登记了，但文件不存在（旧版本不能删除）")
            continue
        try:
            digest = _sha256(_read(path))
        except ChatPromptError as exc:
            problems.append(str(exc))
        else:
            if not isinstance(entry, dict) or entry.get("sha256") != digest:
                problems.append(f"{stem}.md：内容和锁文件记录的哈希不一致，修改没有记录；请运行 $chat-prompt-maintenance")
        if stem not in headings:
            problems.append(f"{stem}：{CHANGELOG_NAME} 里没有 `### {stem}` 条目")
    return problems


def _check_static(directory: Path, lock: dict) -> list[str]:
    try:
        assembled = _sha256(assemble(directory, lock["active"]))
    except ChatPromptError as exc:
        return [str(exc)]
    if lock.get("static_sha256") != assembled:
        return ["static_sha256 和当前版本拼装结果不一致，请重新运行 lock"]
    return []


def check(directory: Path = CHAT_DIR) -> list[str]:
    """返回全部问题；空列表表示文件、锁文件和改版记录一致。"""
    try:
        lock = _load_lock(directory)
    except ChatPromptError as exc:
        return [str(exc)]
    files = _prompt_files(directory)
    problems = _check_active(lock["active"]) + _check_layout(directory)
    for stem, path in files.items():
        problems.extend(_check_file(stem, path, lock["files"]))
    headings, changelog_problems = _changelog_headings(directory)
    problems.extend(changelog_problems)
    problems.extend(_check_registered(directory, lock["files"], headings))
    problems.extend(f"active 里的 {v} 没有登记在 files 中" for v in lock["active"] if isinstance(v, str) and v not in lock["files"])
    addons = lock.get("addons") or {}
    if not isinstance(addons, dict):
        problems.append(f"{LOCK_NAME} 的 addons 必须是对象")
    else:
        problems.extend(_check_addons(addons, lock["files"]))
    if not problems:
        problems.extend(_check_static(directory, lock))
    return problems


def build(directory: Path = CHAT_DIR) -> ChatPrompt:
    lock = _load_lock(directory)
    if problems := _check_active(lock["active"]):
        raise ChatPromptError(problems[0])
    for v in lock["active"]:
        path = version_path(directory, v)
        if not path.exists():
            raise ChatPromptError(f"当前版本文件 {path.name} 不存在")
        if _read(path).splitlines()[:1] != [f"# {v}"]:
            raise ChatPromptError(f"{path.name}：第一行必须是 `# {v}`")
    text = assemble(directory, lock["active"])
    digest = _sha256(text)
    return ChatPrompt(tuple(lock["active"]), text, digest, digest == lock.get("static_sha256"))


@lru_cache(maxsize=1)
def static_prompt() -> ChatPrompt:
    """进程内只读一次；修改提示词文件后需要重启后端。"""
    return build()


def addon(name: str, directory: Path = CHAT_DIR) -> ChatPrompt:
    """可选附加块（analyst、agent）：单独取版本，不并入静态拼装。"""
    lock = _load_lock(directory)
    version = (lock.get("addons") or {}).get(name)
    if not isinstance(version, str) or not version:
        raise ChatPromptError(f"{LOCK_NAME} 没有登记 {name} 附加块，请运行 $chat-prompt-maintenance")
    # 块名和版本名对不上、或版本没登记时，宁可报错也不能把别的正文当工具规则用。
    if problems := _check_addons({name: version}, lock["files"], complete=False):
        raise ChatPromptError(problems[0])
    path = version_path(directory, version)
    if not path.exists():
        raise ChatPromptError(f"当前版本文件 {path.name} 不存在")
    text = _read(path)
    if text.splitlines()[:1] != [f"# {version}"]:
        raise ChatPromptError(f"{path.name}：第一行必须是 `# {version}`")
    digest = _sha256(text)
    return ChatPrompt((version,), text.strip(), digest, digest == lock["files"].get(version, {}).get("sha256"))


@lru_cache(maxsize=1)
def analyst_prompt() -> ChatPrompt:
    """后台推演附加块；和静态提示词一样读一次。"""
    return addon("analyst")


@lru_cache(maxsize=1)
def agent_prompt() -> ChatPrompt:
    """Agent 模式的工具规则；和静态提示词一样读一次。"""
    return addon("agent")


def _discover_addons(files: dict) -> dict[str, str]:
    """锁文件是新建的、又没有指定附加块时，从现有文件里推：每个块只有一个版本才采用。"""
    found: dict[str, list[str]] = {}
    for stem in files:
        if match := _FILE.match(f"{stem}.md"):
            if match.group(1) in ADDONS:
                found.setdefault(match.group(1), []).append(stem)
    for name, versions in found.items():
        if len(versions) > 1:
            raise ChatPromptError(f"{name} 附加块有多个版本（{'、'.join(versions)}），请用 --addon {name}=<版本> 指定")
    return {name: versions[0] for name, versions in found.items()}


def update_lock(directory: Path = CHAT_DIR, active: list[str] | None = None,
                addons: dict[str, str] | None = None) -> dict:
    """登记新版本文件并重算拼装哈希。已登记版本的内容不得改变。"""
    path = directory / LOCK_NAME
    lock = _load_lock(directory) if path.exists() else {"active": [], "files": {}}
    files = dict(lock["files"])
    for stem, file in _prompt_files(directory).items():
        content = _read(file)
        digest = _sha256(content)
        if stem in files and files[stem].get("sha256") != digest:
            raise ChatPromptError(f"{file.name} 已登记过，内容不能再改；请把改动另存为新版本")
        files[stem] = {"sha256": digest, "chars": len(content)}
    new_active = active if active is not None else lock["active"]
    if problems := _check_active(new_active):
        raise ChatPromptError(problems[0])
    if missing := [v for v in new_active if v not in files]:
        raise ChatPromptError(f"找不到版本文件：{missing}")
    if addons is not None:
        new_addons = dict(addons)
    else:
        # 锁文件里已有登记就沿用；整个锁文件是新建的才从现有文件推（每个附加块只有一个版本才采用）。
        new_addons = dict(lock.get("addons") or {}) or _discover_addons(files)
    if problems := _check_addons(new_addons, files):
        raise ChatPromptError(problems[0])
    result = {
        "active": list(new_active),
        "addons": dict(sorted(new_addons.items())),
        "files": dict(sorted(files.items())),
        "static_sha256": _sha256(assemble(directory, new_active)),
        "static_chars": len(assemble(directory, new_active)),
    }
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="聊天提示词检查与锁文件维护")
    sub = parser.add_subparsers(dest="command", required=True)
    check_cmd = sub.add_parser("check")
    check_cmd.add_argument("--dir", type=Path, default=CHAT_DIR)
    lock_cmd = sub.add_parser("lock")
    lock_cmd.add_argument("--active", nargs="+", help="新的当前版本，按 role sources odds method knowledge output 顺序")
    lock_cmd.add_argument("--addon", action="append", default=[], metavar="名称=版本",
                          help="可选附加块，例如 agent=chat_agent_v1；不给就不动已有的登记")
    lock_cmd.add_argument("--dir", type=Path, default=CHAT_DIR)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            problems = check(args.dir)
            for p in problems:
                print(f"- {p}")
            print("通过" if not problems else f"共 {len(problems)} 个问题")
            return 1 if problems else 0
        pairs = [item.split("=", 1) for item in args.addon if "=" in item]
        if len(pairs) != len(args.addon) or any(not name or not version for name, version in pairs):
            raise ChatPromptError("--addon 需要写成 名称=版本，例如 agent=chat_agent_v2")
        addons = dict(pairs) if pairs else None
        result = update_lock(args.dir, args.active, addons)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except ChatPromptError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 1
