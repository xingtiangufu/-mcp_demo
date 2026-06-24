# Character Pack 角色包格式

一个角色包对应一个 JSON 文件，默认放在 `characters/<character_id>.json`。

当前加载顺序：

1. 环境变量 `STARLIGHT_CHARACTER_ID`
2. 默认 `shiki_natsume`

核心约定：

- `core_persona` 是正式的人格标准层，建议作为人工维护主档。
- `core` 保持与运行时代码兼容，当前仍会被 `memory_tools.py` 读取。
- `skill_refs` 指向外部 skill JSON 文件，便于把技能从 prompt 中拆出来。
- `skills` 是旧式摘要层，可保留给轻量展示和回退兼容。
- `experience_seed` 是阅历层，可随着使用逐步增长。
- `memory_policy` 定义哪些字段允许自动写入，哪些必须人工确认。
- `embodied_policy` 预留给后续具身/机械臂仿真扩展。

最小字段：

```json
{
  "character_id": "example_character",
  "display_name": "角色名",
  "persona_weight": 0.7,
  "experience_weight": 0.3,
  "core": {
    "values": [],
    "boundaries": [],
    "speech_style": [],
    "decision_style": [],
    "relationship": "",
    "taboos": [],
    "canonical_examples": []
  },
  "skills": [],
  "experience_seed": []
}
```
