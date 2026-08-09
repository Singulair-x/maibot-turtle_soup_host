# 海龟汤主持人

在群聊或私聊中通过 `/hgt` 主持海龟汤游戏。游戏激活期间，当前聊天流的普通消息会被插件拦截，不会继续交给 MaiBot Planner。

## 使用

- `/hgt`：开启模式，或继续已暂停的游戏。
- `/hgt 帮助`：显示所有命令和游戏消息格式。
- `/hgt 列表`：显示全部海龟汤的编号和汤名。
- `/hgt 开始 [编号]`：随机抽题，或按 `soup.json` 中的编号抽题。
- `/hgt 暂停`：暂停并保存当前游戏。
- `/hgt 结束`：结束游戏并输出汤底。
- `/hgt 结束 1`：结束游戏但不输出汤底。
- `/hgt 导入 <汤面> <汤底> [汤名]`：管理员导入新汤；汤名默认为“无名汤”，各部分可用 `|` 或换行分隔。
- `* 问题`：向主持人提问。
- `- 提示`：请求一条提示。
- `- 整理`：整理当前已经确认的线索，不会透露汤底。
- `+ 猜测`：提交最终揭晓。

在 `[admin]` 的 `qq_numbers` 中填写管理员 QQ 号列表后，列表内的用户才能使用导入命令。导入的题目会直接追加到 `soup.json`，并自动分配新的数字编号。

所有前缀和 OpenAI 兼容接口均可在 `config.toml` 中调整。填写 `url` 为完整的 `/chat/completions` 地址，或填写以 `/v1` 结尾的基础地址；需要鉴权时填写 `api_key`。提问、提示和揭晓统一使用 `llm.model_name` 指定的模型。

题库放在 `soup.json`。每项必须包含唯一的字符串 `id`、`name`、`puzzle` 和 `solution`。

## 测试

在 MaiBot 根目录运行：

```powershell
.venv\Scripts\python.exe -m pytest plugins\turtule_soup_host\tests -q
.venv\Scripts\python.exe -m ruff check plugins\turtule_soup_host
```

联调时先在 `config.toml` 填入可用接口，再启动 MaiBot，在任意群聊或私聊依次发送 `/hgt 开始 1`、`* 他个子很矮吗？`、`+ 他太矮按不到 10 楼，下雨时用伞按按钮`。
