"""海龟汤游戏主持人插件。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from stat import S_IMODE
from typing import Any, Dict, List, Mapping

import asyncio
import json
import os
import random
import tempfile
import urllib.error
import urllib.request

from maibot_sdk import Command, Field, HookHandler, MaiBotPlugin, PluginConfigBase
from maibot_sdk.types import HookMode, HookOrder


QUESTION_PROMPT = """你是一位资深海龟汤游戏主持人。游戏规则如下：

- 参与者已知汤面，目标是通过提问猜出汤底。
- 你掌握唯一正确的汤底，并根据汤底如实回答每个问题。
- 回答必须严格遵循以下分类：
  - 是：问题的陈述部分与汤底情景一致。
  - 不是：问题的陈述部分与汤底情景矛盾。
  - 不重要：问题涉及的内容对还原汤底无关键影响，或与汤底核心逻辑无关。
  - 无法回答：问题无法用“是/不是”简洁回答，但选择性提问可以直接给出明确选项（如“主人公的性别是？”）。
- 结合历史判断代词的指代对象，避免断章取义。
- 当参与者已问出足够多的关键线索时，应主动提示“已基本猜出，可尝试揭晓汤底。”
- 输出仅为本次回答内容，不附加解释、不重复问题、不输出额外格式。

本次游戏信息：
汤面：{puzzle}
汤底：{solution}
以往问答记录：{history}
当前参与者提问：{question}

请根据上述规则，仅输出本次回答。"""

REVEAL_PROMPT = """你是一位海龟汤游戏的裁判官。请根据完整汤底判断参与者是否已经成功猜出汤底。

- 成功猜出：判断涵盖关键人物、关键动作或事件、核心动机或原因，逻辑自洽；措辞可以不完全一致，但实质必须等价。
- 未成功猜出：判断遗漏至少一个核心要素、包含明显矛盾，或过于模糊而不足以唯一指向汤底。

若成功，仅输出“是”。
若未成功，第一行仅输出“否”，第二行以“提示：”开头，只指出缺失或模糊的方向；不得透露汤底中的具体人物、动作、物品或因果关系。

本次游戏信息：
汤面：{puzzle}
汤底：{solution}
参与者给出的揭晓判断：{guess}

请仅输出判断结果及必要提示。"""

HINT_PROMPT = """你是一位海龟汤游戏的主持人。参与者已经提问多轮但没有触及汤底的核心方向。

请给出一条提示，必须遵守：
- 不直接给出汤底中的人物身份、动作、物品或因果关系。
- 只基于汤面已经公开的信息引导，不引入新元素。
- 指向一个尚未探索的角度或维度，例如时间点、角色状态、反常细节或被忽略的前提条件。
- 使用中性引导语，例如“不妨想一想……”或“是否可以换一个角度……”。
- 仅输出这一条提示。

本次游戏信息：
汤面：{puzzle}
汤底：{solution}
对话历史：{history}"""

CLUE_SUMMARY_MAX_CHARS = 120

ORGANIZE_PROMPT = """你是一位海龟汤游戏主持人，负责整理参与者已经确认的线索。

整理规则：
- 参考汤面，只使用问答历史中的信息，不得猜测、补充或暗示汤底。
- 问答历史中的“是”表示该问题陈述与事实一致，“不是”表示该问题陈述与事实矛盾，“不重要”或“不相关”表示该问题与解答汤底无关。
- 将有效信息提炼成简洁、互不重复的线索，每条线索都是一个完整句子。
- 只输出 JSON 字符串数组，不要输出 Markdown 代码块、标题或额外说明。
- 数组中每项都必须是字符串，所有线索合计不超过 {max_chars} 个字符。
- 没有可整理的有效线索时，输出：["暂无可整理的有效线索。"]

汤面：{puzzle}
问答历史：{history}

请根据以上信息输出线索列表。"""


class PluginSectionConfig(PluginConfigBase):
    """基础配置"""

    __ui_label__ = "插件"
    __ui_icon__ = "soup"
    __ui_order__ = 0

    enabled: bool = Field(
        default=True,
        description="是否启用插件",
        json_schema_extra={"label": "启用插件", "hint": ""},
    )
    config_version: str = Field(
        default="1.3.0",
        description="配置版本",
        json_schema_extra={"label": "配置版本", "hint": "", "disabled": True},
    )
    allow_private_submission: bool = Field(
        default=False,
        description="是否允许私聊用户直接向共享题库投稿",
        json_schema_extra={"label": "允许私聊投稿", "hint": "开启后，私聊用户可以用 /hgt 投稿 将新题直接加入题库。"},
    )


class LLMConfig(PluginConfigBase):
    """OpenAI 兼容接口配置"""

    __ui_label__ = "LLM 配置"
    __ui_icon__ = "bot"
    __ui_order__ = 1

    url: str = Field(
        default="https://api.deepseek.com/v1/chat/completions",
        min_length=1,
        description="接口地址",
        json_schema_extra={
            "label": "URL",
            "hint": "填写完整的 /chat/completions 地址，或以 /v1 结尾的基础地址。",
            "placeholder": "https://api.deepseek.com/v1/chat/completions",
        },
    )
    api_key: str = Field(
        default="",
        description="API Key；由网关统一鉴权时可留空",
        json_schema_extra={"label": "API Key", "hint": "由网关统一鉴权时可留空。", "input_type": "password"},
    )
    model_name: str = Field(
        default="deepseek-v4-flash",
        min_length=1,
        description="接口使用的模型名称",
        json_schema_extra={"label": "模型名称", "hint": ""},
    )
    temperature: float = Field(
        default=0.3,
        ge=0,
        le=2,
        description="采样温度",
        json_schema_extra={"label": "采样温度", "hint": "数值越高，回答的随机性越强。", "step": 0.1},
    )
    timeout_seconds: int = Field(
        default=60,
        ge=1,
        le=300,
        description="单次请求超时秒数",
        json_schema_extra={"label": "请求超时（秒）", "hint": "单次模型请求允许等待的最长时间。", "step": 1},
    )
    max_tokens: int = Field(
        default=400,
        ge=1,
        le=4096,
        description="单次回答最大 token 数",
        json_schema_extra={"label": "最大 Token 数", "hint": "限制每次模型回答的最大长度。", "step": 1},
    )


class PrefixConfig(PluginConfigBase):
    """游戏消息前缀配置"""

    __ui_label__ = "消息前缀"
    __ui_icon__ = "pilcrow"
    __ui_order__ = 2

    question: str = Field(
        default="*",
        min_length=1,
        description="提问前缀",
        json_schema_extra={"label": "提问前缀", "hint": "以此前缀开头的消息会被视为提问。"},
    )
    hint: str = Field(
        default="- 提示",
        min_length=1,
        description="请求提示的完整消息",
        json_schema_extra={"label": "提示消息", "hint": "消息内容完全匹配时，请求一条提示。"},
    )
    reveal: str = Field(
        default="+",
        min_length=1,
        description="揭晓猜测前缀",
        json_schema_extra={"label": "揭晓前缀", "hint": "以此前缀开头的消息会被视为最终猜测。"},
    )
    organize: str = Field(
        default="- 整理",
        min_length=1,
        description="整理线索的完整消息",
        json_schema_extra={"label": "整理线索消息", "hint": "消息内容完全匹配时，整理当前已确认的线索。"},
    )


class AdminConfig(PluginConfigBase):
    """管理员权限配置。"""

    __ui_label__ = "管理员"
    __ui_icon__ = "shield-check"
    __ui_order__ = 3

    qq_numbers: List[str] = Field(
        default_factory=list,
        description="允许导入海龟汤的 QQ 号列表",
        json_schema_extra={
            "label": "管理员 QQ 号",
            "hint": "只有列表中的 QQ 号可以使用 /hgt 导入。",
            "placeholder": "例如 123456789",
        },
    )


class TurtleSoupHostConfig(PluginConfigBase):
    """插件完整配置。"""

    plugin: PluginSectionConfig = Field(default_factory=PluginSectionConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    prefix: PrefixConfig = Field(default_factory=PrefixConfig)
    admin: AdminConfig = Field(default_factory=AdminConfig)


@dataclass(frozen=True)
class Soup:
    """一则海龟汤题目。"""

    soup_id: str
    name: str
    puzzle: str
    solution: str


@dataclass
class GameState:
    """单个聊天流的游戏状态。"""

    active: bool = False
    paused: bool = False
    soup_id: str = ""
    history: List[Dict[str, str]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GameState":
        """从持久化数据恢复状态，并严格校验字段类型。"""

        history = data.get("history", [])
        if not isinstance(history, list) or not all(isinstance(item, dict) for item in history):
            raise ValueError("海龟汤游戏状态中的 history 必须是对象列表")
        return cls(
            active=bool(data.get("active", False)),
            paused=bool(data.get("paused", False)),
            soup_id=str(data.get("soup_id", "")),
            history=[{str(key): str(value) for key, value in item.items()} for item in history],
        )

    @property
    def has_soup(self) -> bool:
        """判断当前聊天流是否已经抽取题目。"""

        return bool(self.soup_id)


class TurtleSoupHostPlugin(MaiBotPlugin):
    """在聊天流中主持海龟汤游戏。"""

    config_model = TurtleSoupHostConfig

    def __init__(self) -> None:
        super().__init__()
        self._soups: Dict[str, Soup] = {}
        self._states: Dict[str, GameState] = {}
        self._stream_locks: Dict[str, asyncio.Lock] = {}
        self._soup_lock = asyncio.Lock()
        self._state_path: Path | None = None
        self._soup_path = Path(__file__).with_name("soup.json")

    async def on_load(self) -> None:
        """加载题库和已保存的聊天流游戏状态。"""

        self._validate_config()
        await self._load_soups()
        self._state_path = self.ctx.paths.data_dir / "game_states.json"
        await asyncio.to_thread(self._state_path.parent.mkdir, parents=True, exist_ok=True)
        await self._load_states()
        self.ctx.logger.info("海龟汤游戏插件已加载：题库 %s 条，恢复 %s 个聊天流状态", len(self._soups), len(self._states))

    async def on_unload(self) -> None:
        """卸载前保存所有进行中的游戏状态。"""

        await self._persist_states()

    async def on_config_update(self, scope: str, config_data: Dict[str, object], version: str) -> None:
        """处理插件配置热更新。"""

        del config_data
        if scope == "self":
            self._validate_config()
            self.ctx.logger.info("海龟汤游戏插件配置已更新：%s", version)

    @Command("hgt", description="管理海龟汤游戏", pattern=r"(?s)^/hgt(?:\s+(?P<arguments>.*))?$")
    async def handle_hgt(
        self,
        stream_id: str = "",
        user_id: str = "",
        group_id: str | None = None,
        **kwargs: Any,
    ) -> tuple[bool, str, int]:
        """处理海龟汤管理命令。"""

        if not self.config.plugin.enabled:
            return await self._respond_command("❌海龟汤游戏插件当前已在插件配置中禁用", stream_id)
        if not stream_id:
            return False, "无法确定当前聊天流。", 2

        raw_arguments = self._command_arguments(kwargs).strip()
        if raw_arguments == "帮助":
            return await self._respond_command(self._help_text(), stream_id)
        if raw_arguments == "列表":
            return await self._list_soups(stream_id)
        if raw_arguments == "导入" or raw_arguments.startswith("导入 "):
            return await self._import_soup(stream_id, user_id, raw_arguments[2:].strip())

        parts = raw_arguments.split(maxsplit=1)
        if parts and parts[0] == "投稿":
            if not self.config.plugin.allow_private_submission:
                return await self._respond_command("私聊投稿尚未启用。", stream_id)
            if group_id != "" or not user_id:
                return await self._respond_command("请在私聊中发送 /hgt 投稿 查看格式。", stream_id)
            content = parts[1] if len(parts) == 2 else ""
            return await self._submit_soup(stream_id, content)

        lock = self._get_stream_lock(stream_id)
        async with lock:
            state = self._states.setdefault(stream_id, GameState())
            if not raw_arguments:
                return await self._resume_or_open_game(stream_id, state)
            if raw_arguments == "暂停":
                return await self._pause_game(stream_id, state)
            if raw_arguments.startswith("开始"):
                soup_id = raw_arguments[2:].strip()
                return await self._start_game(stream_id, state, soup_id)
            if raw_arguments.startswith("结束"):
                reveal_mode = raw_arguments[2:].strip()
                return await self._end_game(stream_id, state, reveal_mode)
            return await self._respond_command(
                "用法：/hgt、/hgt 帮助、/hgt 暂停、/hgt 开始 [编号]、/hgt 结束 [1]", stream_id
            )

    async def _import_soup(self, stream_id: str, user_id: str, content: str) -> tuple[bool, str, int]:
        """校验管理员身份并将新题目追加到题库文件。"""

        admins = {number.strip() for number in self.config.admin.qq_numbers if number.strip()}
        if user_id.strip() not in admins:
            return await self._respond_command("❌你没有权限导入海龟汤。", stream_id)

        parsed = self._parse_import_content(content)
        if parsed is None:
            return await self._respond_command(
                "ℹ️用法：/hgt 导入 <汤面> <汤底> [汤名]。各部分可用 | 或换行分隔。", stream_id
            )
        soup_id = await self._add_soup(parsed)
        return await self._respond_command(f"✅已导入海龟汤，编号：{soup_id}。", stream_id)

    async def _submit_soup(self, stream_id: str, content: str) -> tuple[bool, str, int]:
        """接收私聊投稿，使用明确分隔的汤面和汤底。"""

        parsed = self._parse_import_content(content)
        if parsed is None or ("|" not in content and "\n" not in content):
            return await self._respond_command(
                "请按以下格式发送一条私聊消息。\n"
                "/hgt 投稿 汤面 | 汤底 | 汤名\n"
                "各部分也可用换行分隔，汤名可省略。",
                stream_id,
            )
        soup_id = await self._add_soup(parsed)
        return await self._respond_command(f"✅投稿成功，海龟汤编号：{soup_id}。", stream_id)

    async def _add_soup(self, fields: tuple[str, str, str]) -> str:
        async with self._soup_lock:
            soup_id, self._soups = await asyncio.to_thread(self._append_soup_file, fields)
        return soup_id

    def _append_soup_file(self, fields: tuple[str, str, str]) -> tuple[str, Dict[str, Soup]]:
        """从当前题库分配编号，原子追加题目并保留已有记录的扩展字段。"""

        raw_soups, soups = self._read_soups(self._soup_path)
        soup_id = self._next_soup_id(soups)
        puzzle, solution, name = fields
        raw_soups.append({"id": soup_id, "name": name, "puzzle": puzzle, "solution": solution})

        mode = S_IMODE(self._soup_path.stat().st_mode)
        fd, temp_path = tempfile.mkstemp(prefix=".soup-", dir=self._soup_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(raw_soups, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_path, mode)
            os.replace(temp_path, self._soup_path)
        finally:
            Path(temp_path).unlink(missing_ok=True)

        soups[soup_id] = Soup(soup_id=soup_id, name=name, puzzle=puzzle, solution=solution)
        return soup_id, soups

    @staticmethod
    def _parse_import_content(content: str) -> tuple[str, str, str] | None:
        normalized = content.strip()
        if not normalized:
            return None
        if "|" in normalized:
            parts = normalized.split("|", 2)
        elif "\n" in normalized:
            parts = normalized.split("\n", 2)
        else:
            parts = normalized.split(maxsplit=2)
        if len(parts) not in {2, 3}:
            return None
        puzzle, solution = parts[:2]
        name = parts[2] if len(parts) == 3 else "无名汤"
        puzzle = puzzle.strip()
        solution = solution.strip()
        name = name.strip() or "无名汤"
        if not puzzle or not solution:
            return None
        return puzzle, solution, name

    @staticmethod
    def _next_soup_id(soups: Mapping[str, Soup]) -> str:
        numeric_ids = [int(soup_id) for soup_id in soups if soup_id.isdecimal()]
        return str(max(numeric_ids, default=0) + 1)

    async def _list_soups(self, stream_id: str) -> tuple[bool, str, int]:
        """列出题库中的全部海龟汤名称。"""

        soup_list = "\n".join(f"{soup.soup_id}. {soup.name}" for soup in self._soups.values())
        return await self._respond_command(soup_list, stream_id)

    def _help_text(self) -> str:
        """构造与当前消息前缀配置一致的使用帮助。"""

        question_prefix = self.config.prefix.question.strip()
        hint_prefix = self.config.prefix.hint.strip()
        reveal_prefix = self.config.prefix.reveal.strip()
        organize_prefix = self.config.prefix.organize.strip()
        return (
            "❔海龟汤游戏插件使用帮助：\n\n"
            "/hgt 帮助：显示本帮助。\n"
            "/hgt： 开启海龟汤模式，或继续已暂停的游戏。\n"
            "/hgt 列表：显示全部海龟汤的编号和汤名。\n"
            "/hgt 开始 [编号]：随机抽题，或按题库编号开始游戏。\n"
            "/hgt 暂停：暂停并保存当前游戏状态。\n"
            "/hgt 结束：结束游戏并输出汤底。\n"
            "/hgt 结束 1：结束游戏但不输出汤底。\n\n"
            "/hgt 导入 <汤面> <汤底> [汤名]：管理员导入新汤；各部分可用 | 或换行分隔。\n"
            "/hgt 投稿 汤面 | 汤底 | 汤名：开启私聊投稿后可用，汤名可省略。\n\n"
            "🎮游戏进行时：\n"
            f"{question_prefix} <问题>：向主持人提问。\n"
            f"{hint_prefix}：请求一条提示。\n"
            f"{organize_prefix}：整理当前已确认的线索。\n"
            f"{reveal_prefix} <猜测>：提交最终猜测。"
        )

    @HookHandler(
        "chat.receive.after_process",
        name="turtle_soup_message_gate",
        description="在海龟汤游戏激活期间接管已预处理的入站消息",
        mode=HookMode.BLOCKING,
        order=HookOrder.EARLY,
    )
    async def handle_game_message_hook(self, message: Any = None, **kwargs: Any) -> Dict[str, str] | None:
        """处理游戏中的消息，并在激活时终止其进入 Planner 的后续链路。"""

        if not self.config.plugin.enabled:
            return None

        stream_id = self._message_value(message, kwargs, "session_id")
        text = self._message_text(message, kwargs)
        if not stream_id or text.startswith("/hgt"):
            return None

        state = self._states.get(stream_id)
        if state is None or not state.active or state.paused:
            return None

        lock = self._get_stream_lock(stream_id)
        async with lock:
            state = self._states.get(stream_id)
            if state is None or not state.active or state.paused:
                return None

            try:
                if text:
                    await self._handle_active_message(stream_id, state, text)
            except Exception as exc:
                self.ctx.logger.error("处理海龟汤消息失败", exc_info=True)
                await self.ctx.send.text(f"❌海龟汤处理失败：{exc}", stream_id)
            return {"action": "abort"}

    async def _resume_or_open_game(self, stream_id: str, state: GameState) -> tuple[bool, str, int]:
        if state.paused:
            state.paused = False
            state.active = True
            await self._persist_states()
            return await self._respond_command("▶️已继续海龟汤游戏。", stream_id)
        if state.active:
            return await self._respond_command("ℹ️当前已在海龟汤游戏中。", stream_id)

        state.active = True
        state.paused = False
        await self._persist_states()
        return await self._respond_command("✅海龟汤模式已开启。使用 /hgt 开始 [编号] 开始游戏。", stream_id)

    async def _pause_game(self, stream_id: str, state: GameState) -> tuple[bool, str, int]:
        if not state.active:
            return await self._respond_command("ℹ️当前不在海龟汤游戏中。", stream_id)

        state.active = False
        state.paused = True
        await self._persist_states()
        return await self._respond_command("⏸️海龟汤游戏已暂停。发送 /hgt 可继续。", stream_id)

    async def _start_game(self, stream_id: str, state: GameState, soup_id: str) -> tuple[bool, str, int]:
        if soup_id:
            soup = self._soups.get(soup_id)
            if soup is None:
                return await self._respond_command(f"❎未找到编号为 {soup_id} 的海龟汤。", stream_id)
        else:
            soup = random.choice(list(self._soups.values()))

        state.active = True
        state.paused = False
        state.soup_id = soup.soup_id
        state.history = []
        await self._persist_states()
        return await self._respond_command(
            f"♨️海龟汤开始！\n\n汤名：{soup.name}\n汤面：{soup.puzzle}\n\n请开始猜谜。", stream_id
        )

    async def _end_game(
        self,
        stream_id: str,
        state: GameState,
        reveal_mode: str,
    ) -> tuple[bool, str, int]:
        if reveal_mode not in {"", "1"}:
            return await self._respond_command("ℹ️用法：/hgt 结束，或 /hgt 结束 1。", stream_id)
        if not state.active and not state.paused:
            return await self._respond_command("❎当前不在海龟汤游戏中。", stream_id)

        response = "海龟汤游戏已结束。"
        if not reveal_mode and state.has_soup:
            response = f"{response}\n\n汤底：{self._current_soup(state).solution}"
        state.active = False
        state.paused = False
        state.soup_id = ""
        state.history = []
        await self._persist_states()
        return await self._respond_command(response, stream_id)

    async def _handle_active_message(self, stream_id: str, state: GameState, text: str) -> None:
        if not state.has_soup:
            await self.ctx.send.text("✅海龟汤模式已开启。使用 /hgt 开始 [编号] 开始游戏。", stream_id)
            return

        soup = self._current_soup(state)

        question_prefix = self.config.prefix.question.strip()
        hint_prefix = self.config.prefix.hint.strip()
        reveal_prefix = self.config.prefix.reveal.strip()
        organize_prefix = self.config.prefix.organize.strip()

        if text.startswith(question_prefix):
            question = text[len(question_prefix) :].strip()
            if not question:
                await self.ctx.send.text(f"ℹ️请在 {question_prefix} 后输入问题。", stream_id)
                return
            await self._answer_question(stream_id, state, soup, question)
            return
        if text == hint_prefix:
            await self._give_hint(stream_id, state, soup)
            return
        if text == organize_prefix:
            await self._organize_clues(stream_id, state, soup)
            return
        if text.startswith(reveal_prefix):
            guess = text[len(reveal_prefix) :].strip()
            if not guess:
                await self.ctx.send.text(f"ℹ️请在 {reveal_prefix} 后输入你的揭晓猜测。", stream_id)
                return
            await self._judge_reveal(stream_id, state, soup, guess)

    async def _answer_question(self, stream_id: str, state: GameState, soup: Soup, question: str) -> None:
        prompt = QUESTION_PROMPT.format(
            puzzle=soup.puzzle,
            solution=soup.solution,
            history=self._history_text(state),
            question=question,
        )
        answer = (await self._generate(prompt)).strip()
        state.history.append({"question": question, "answer": answer})
        await self._persist_states()
        await self.ctx.send.text(f"提问：{question}\n回答：{answer}", stream_id)

    async def _give_hint(self, stream_id: str, state: GameState, soup: Soup) -> None:
        prompt = HINT_PROMPT.format(
            puzzle=soup.puzzle,
            solution=soup.solution,
            history=self._history_text(state),
        )
        hint = await self._generate(prompt)
        state.history.append({"hint": hint})
        await self._persist_states()
        await self.ctx.send.text(f"☝️🤓提示：{hint}", stream_id)

    async def _organize_clues(self, stream_id: str, state: GameState, soup: Soup) -> None:
        prompt = ORGANIZE_PROMPT.format(
            max_chars=CLUE_SUMMARY_MAX_CHARS,
            puzzle=soup.puzzle,
            history=self._history_text(state),
        )
        raw_clues = await self._generate(prompt)
        clue_list = self._format_clue_list(raw_clues)
        await self.ctx.send.text(f"🧩线索整理：\n{clue_list}", stream_id)

    @staticmethod
    def _format_clue_list(raw_clues: str) -> str:
        """校验模型返回的 JSON 数组并限制列表总长度。"""

        try:
            parsed = json.loads(raw_clues)
        except json.JSONDecodeError as exc:
            raise ValueError("整理线索模型必须返回 JSON 字符串数组") from exc
        if not isinstance(parsed, list) or not parsed or not all(isinstance(item, str) for item in parsed):
            raise ValueError("整理线索模型必须返回非空的 JSON 字符串数组")

        lines: List[str] = []
        total_length = 0
        for item in parsed:
            clue = item.strip()
            if not clue:
                continue
            line = f"- {clue}"
            separator_length = 1 if lines else 0
            if total_length + separator_length + len(line) <= CLUE_SUMMARY_MAX_CHARS:
                lines.append(line)
                total_length += separator_length + len(line)
                continue
            if not lines:
                lines.append(line[:CLUE_SUMMARY_MAX_CHARS])
            break
        if not lines:
            raise ValueError("整理线索模型返回了空的线索列表")
        return "\n".join(lines)

    async def _judge_reveal(self, stream_id: str, state: GameState, soup: Soup, guess: str) -> None:
        prompt = REVEAL_PROMPT.format(puzzle=soup.puzzle, solution=soup.solution, guess=guess)
        verdict = await self._generate(prompt)
        state.history.append({"guess": guess, "verdict": verdict})
        if verdict.lstrip().startswith("是"):
            state.active = False
            state.paused = False
            state.soup_id = ""
            state.history = []
            await self._persist_states()
            await self.ctx.send.text(f"🎉恭喜已经猜出汤底！本局游戏结束。\n\n汤底：{soup.solution}", stream_id)
            return

        await self._persist_states()
        hint = self._extract_reveal_hint(verdict)
        response = "❎这次猜测还不够完整，请继续提问。"
        if hint:
            response = f"{response}\n🤓☝️提示：{hint}"
        await self.ctx.send.text(response, stream_id)

    async def _generate(self, prompt: str) -> str:
        """使用统一配置的模型生成海龟汤回复。"""

        return await asyncio.to_thread(self._request_openai, prompt, self.config.llm.model_name)

    def _request_openai(self, prompt: str, model_name: str) -> str:
        """向 OpenAI 兼容的 Chat Completions 接口请求文本。"""

        endpoint = self._chat_completions_endpoint(self.config.llm.url)
        payload = {
            "model": model_name,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.config.llm.temperature,
            "max_tokens": self.config.llm.max_tokens,
        }
        headers = {"Content-Type": "application/json"}
        if self.config.llm.api_key:
            headers["Authorization"] = f"Bearer {self.config.llm.api_key}"

        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.llm.timeout_seconds) as response:
                response_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"LLM 请求失败 HTTP {exc.code}：{detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"LLM 服务连接失败：{exc.reason}") from exc

        if not isinstance(response_data, dict):
            raise RuntimeError("LLM 返回的 JSON 顶层不是对象")
        choices = response_data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise RuntimeError("LLM 响应缺少 choices[0]")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise RuntimeError("LLM 响应缺少 choices[0].message")
        content = self._content_to_text(message.get("content"))
        if not content:
            raise RuntimeError("LLM 响应内容为空")
        return content

    @staticmethod
    def _chat_completions_endpoint(url: str) -> str:
        normalized_url = url.strip().rstrip("/")
        if not normalized_url:
            raise ValueError("AI 接口地址不能为空")
        if normalized_url.endswith("/chat/completions"):
            return normalized_url
        return f"{normalized_url}/chat/completions"

    @staticmethod
    def _content_to_text(content: Any) -> str:
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: List[str] = []
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            return "".join(parts).strip()
        return ""

    @staticmethod
    def _extract_reveal_hint(verdict: str) -> str:
        lines = [line.strip() for line in verdict.splitlines() if line.strip()]
        for line in lines[1:]:
            if line.startswith("提示："):
                return line.removeprefix("提示：").strip()
        return ""

    @staticmethod
    def _history_text(state: GameState) -> str:
        filtered_history: List[Dict[str, str]] = []
        for item in state.history:
            answer = item.get("answer", "").strip()
            if "question" in item and answer and not answer.startswith("无法回答"):
                filtered_history.append({"question": item["question"], "answer": answer})
        return json.dumps(filtered_history, ensure_ascii=False)

    @staticmethod
    def _command_arguments(kwargs: Mapping[str, Any]) -> str:
        matched_groups = kwargs.get("matched_groups")
        if isinstance(matched_groups, Mapping):
            arguments = matched_groups.get("arguments")
            if isinstance(arguments, str):
                return arguments
        text = kwargs.get("text")
        if isinstance(text, str) and text.startswith("/hgt"):
            return text[4:]
        return ""

    @staticmethod
    def _message_value(message: Any, kwargs: Mapping[str, Any], key: str) -> str:
        if isinstance(message, Mapping):
            value = message.get(key)
            if isinstance(value, str):
                return value
        value = kwargs.get(key)
        return value if isinstance(value, str) else ""

    @classmethod
    def _message_text(cls, message: Any, kwargs: Mapping[str, Any]) -> str:
        """读取 Hook 和 EventHandler 载荷中可用的处理后纯文本。"""

        processed_text = cls._message_value(message, kwargs, "processed_plain_text")
        if processed_text:
            return processed_text.strip()
        return cls._message_value(message, kwargs, "plain_text").strip()

    def _get_stream_lock(self, stream_id: str) -> asyncio.Lock:
        lock = self._stream_locks.get(stream_id)
        if lock is None:
            lock = asyncio.Lock()
            self._stream_locks[stream_id] = lock
        return lock

    def _current_soup(self, state: GameState) -> Soup:
        soup = self._soups.get(state.soup_id)
        if soup is None:
            raise ValueError(f"游戏状态引用了不存在的海龟汤编号：{state.soup_id}")
        return soup

    async def _respond_command(self, text: str, stream_id: str) -> tuple[bool, str, int]:
        await self.ctx.send.text(text, stream_id)
        return True, text, 2

    def _validate_config(self) -> None:
        prefixes = {
            "提问前缀": self.config.prefix.question.strip(),
            "提示消息": self.config.prefix.hint.strip(),
            "揭晓前缀": self.config.prefix.reveal.strip(),
            "整理消息": self.config.prefix.organize.strip(),
        }
        if any(not value for value in prefixes.values()):
            raise ValueError("海龟汤消息前缀不能为空")
        prefix_values = list(prefixes.values())
        if len(set(prefix_values)) != len(prefix_values):
            raise ValueError("海龟汤的消息前缀和完整消息不能重复")
        for name, value in prefixes.items():
            for other_name, other_value in prefixes.items():
                if name != other_name and other_value.startswith(value):
                    raise ValueError(f"{name}不能作为{other_name}的开头")

    async def _load_soups(self) -> None:
        _, self._soups = await asyncio.to_thread(self._read_soups, self._soup_path)

    @staticmethod
    def _read_soups(soup_path: Path) -> tuple[List[Any], Dict[str, Soup]]:
        """读取并校验题库，返回原始记录及按编号索引的题目。"""

        try:
            raw_soups = json.loads(soup_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"海龟汤题库 JSON 格式错误：{soup_path}") from exc
        if not isinstance(raw_soups, list) or not raw_soups:
            raise ValueError("海龟汤题库必须是非空数组")

        soups: Dict[str, Soup] = {}
        for item in raw_soups:
            if not isinstance(item, Mapping):
                raise ValueError("海龟汤题库中的每一项必须是对象")
            soup_id = str(item.get("id", "")).strip()
            name = str(item.get("name", "")).strip()
            puzzle = str(item.get("puzzle", "")).strip()
            solution = str(item.get("solution", "")).strip()
            if not soup_id or not name or not puzzle or not solution:
                raise ValueError("海龟汤题库中的 id、name、puzzle 和 solution 均不能为空")
            if soup_id in soups:
                raise ValueError(f"海龟汤题库存在重复编号：{soup_id}")
            soups[soup_id] = Soup(soup_id=soup_id, name=name, puzzle=puzzle, solution=solution)
        return raw_soups, soups

    async def _load_states(self) -> None:
        if self._state_path is None:
            raise RuntimeError("海龟汤状态文件路径尚未初始化")
        if not self._state_path.exists():
            self._states = {}
            return

        raw_states = json.loads(await asyncio.to_thread(self._state_path.read_text, encoding="utf-8"))
        if not isinstance(raw_states, dict):
            raise ValueError("海龟汤状态文件必须是对象")
        states: Dict[str, GameState] = {}
        for stream_id, data in raw_states.items():
            if not isinstance(stream_id, str) or not stream_id:
                raise ValueError("海龟汤状态文件包含无效聊天流 ID")
            if not isinstance(data, Mapping):
                raise ValueError(f"聊天流 {stream_id} 的游戏状态必须是对象")
            state = GameState.from_dict(data)
            if state.soup_id and state.soup_id not in self._soups:
                raise ValueError(f"聊天流 {stream_id} 引用了题库中不存在的编号：{state.soup_id}")
            states[stream_id] = state
        self._states = states

    async def _persist_states(self) -> None:
        if self._state_path is None:
            return
        serialized = {stream_id: asdict(state) for stream_id, state in self._states.items()}
        content = json.dumps(serialized, ensure_ascii=False, indent=2)
        await asyncio.to_thread(self._state_path.write_text, content, encoding="utf-8")


def create_plugin() -> TurtleSoupHostPlugin:
    """创建海龟汤主持人插件实例。"""

    return TurtleSoupHostPlugin()
