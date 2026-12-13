# DIALux Automation Skill (`dialux-automation`)

面向 Windows + DIALux evo 14.1（中文版）的端到端照明设计自动化工具链技能包，将 CAD 读图、照度预计算、BIM `.ifc` 生成与 DIALux 桌面 UI 自动化串联为可复现的流水线，**最终输出带完整有效计算结果的 `.evo` 工程文件**（再由人工在 DIALux `报表` 页按需勾选章节导出 PDF）。

## 目录结构

```text
dialux-automation/
├── .github/workflows/ci.yml  # 离线模块语法检查与单元测试 CI
├── CHANGELOG.md              # 版本演进与工程避坑沉淀
├── LICENSE                   # MIT License
├── README.md                 # 安装与使用说明（人类可读）
├── SKILL.md                  # AI Agent 技能入口、UIA 控件表与避坑指南
├── requirements.txt          # Python 依赖清单
├── examples/
│   └── building.json         # 脱敏的 IFC 建模示例配置
├── tests/
│   └── test_offline_pipeline.py # 离线流水线单元测试（无需 DIALux GUI）
└── scripts/
    ├── dwg_inspect.py        # 解析 .dwg/.dxf 图层、包围盒、闭合轮廓、线段与标注文字
    ├── lighting_calc.py      # 流明法与 IES 逐点法预计算灯具数量、间距与均匀度 U0
    ├── ifc_builder.py        # 从 JSON 生成含材质颜色/钢柱/多部件家具的 IFC2x3 模型
    ├── dialux_ui.py          # DIALux evo 14.1 UIA + exebox 沙盒桌面接管可复用库
    └── desktop_ctl.py        # 通用 Windows 桌面截图（支持 PrintWindow）与键鼠 CLI
```

## 安装方法（给其他 AI Agent 使用）

1. 克隆本仓库到对应 Agent 的 skills 目录：
   - **Antigravity（全局）**：
     ```powershell
     git clone https://github.com/chaconnee/dialux-automation.git "$HOME\.gemini\config\skills\dialux-automation"
     ```
   - **Antigravity（项目级）**：克隆到 `<workspace>\.agents\skills\dialux-automation`（或 `.agent\skills\dialux-automation`）
   - **Claude Code / Codex / 其他支持 `SKILL.md` 的 Agent**：克隆到 `~/.claude/skills/dialux-automation`、`~/.codex/skills/dialux-automation` 或项目 `.skills/` 目录
   - 若工具不支持自动加载 Skill，直接让 Agent 先读取 `SKILL.md` 后按其中命令调用 `scripts/` 即可。

2. 安装 Python 依赖（Windows 环境）：
   ```powershell
   pip install -r requirements.txt
   ```

3. 运行离线验证（无需安装 DIALux）：
   ```powershell
   python -m unittest discover -s tests -v
   python scripts/ifc_builder.py examples/building.json --out sample.ifc
   ```

3. 路径说明（已支持自动探测，通常无需修改）：
   - `dialux_ui.py` 会通过 `DIALUX_EXE` 环境变量、`PATH`、常见安装目录（`D:\Dialux\`、`C:\Program Files\DIAL GmbH\DIALux\`）及 Windows 注册表自动查找 `DIALux_x64.exe`。
   - `dwg_inspect.py` 仅在直接传入 `.dwg` 时需要 AutoCAD `accoreconsole.exe`（支持 `ACCORE_EXE` 环境变量与常见路径自动探测）；直接传入 `.dxf` 无需 AutoCAD。

## 使用前提与注意事项

- **系统与软件版本**：Windows + DIALux evo 14.1（简体中文界面）。若使用英文版 DIALux，需在 `dialux_ui.py` 的弹窗标题匹配元组中补充或调整对应英文关键词。
- **沙盒隔离执行**：在受限桌面（如 `WinSta0\exebox-*`）中自动化 DIALux 时，应使用 `dialux_ui.py` 在单个 Python 进程内完成“启动 -> 操作 -> `PrintWindow` 截图 -> 按新建 PID 清理”，避免调用 `SetForegroundWindow`、`SetCursorPos`、`mss` 或 `pyautogui`。
- **关键工程检查点**：
  - 导入 IFC 后立即保存 `*_base.evo` 检查点，后续调试直接命令行载入 `.evo`。
  - 工艺设备/工作台建模尽量低于工作面（如 `<= 0.75 m`），货架采用镂空框架建模，避免切穿 `0.80 m` 工作面产生 `0 lx` 阴影黑洞。
  - 修改已有计算结果的工程前先调用 `discard_results_if_needed()` 清空旧结果，防止弹出模态确认框阻塞流程。
  - 选择空间子预设优先使用 `select_space_subprofile()`（`VK_HOME` + `VK_DOWN` + `VK_RETURN`），并注意回车可能自动关闭外层弹窗；完成后核对 `ProfileApplication` 与工作面高度（`0.800 m`）。
  - 最终交付带有效计算结果的 `.evo` 文件：人工打开后若见顶部 `计算` 按钮置灰，说明已有最新有效结果，直接切到 `报表 -> 编辑` 勾选所需章节（如取消空的 `街道 1`、冗余坐标表或 `词汇表`）手动另存为 PDF 即可。
