# Novel Engine Template

一个可 fork 的中文长篇小说 AI 写作引擎模板。核心流程是：

`Director 章节设计 → Writer 初稿 → Critic 评审 → Patch Reviser 局部修订 → Quality Gate → Archivist 更新状态库`

## 适合做什么

- 写长篇网文/类型小说，保持章节连续性。
- 用 `state_db/` 保存角色状态、世界规则、最近章节、伏笔。
- 每章从 `plot/vol*/act*.md` 读取单章节拍，自动组装不同 Agent 需要的上下文。
- Critic 不通过时优先做局部 patch 修订，避免整章重抽卡导致设定漂移。

## 快速开始

```bash
git clone https://github.com/<your-name>/<repo>.git
cd <repo>
python -m venv .venv
source .venv/bin/activate
pip install -r engine/requirements.txt
cp .env.example .env
```

编辑 `.env`，填入你的 OpenAI 兼容接口配置：

```bash
export OPENAI_API_KEY="your-api-key"
export OPENAI_BASE_URL="https://api.openai.com/v1"
export NOVEL_ENGINE_MODEL="gpt-4o"
```

也可以直接在命令前传环境变量：

```bash
OPENAI_API_KEY="your-api-key" OPENAI_BASE_URL="https://api.openai.com/v1" NOVEL_ENGINE_MODEL="gpt-4o" python -m engine.main_orchestrator --chapter 1
```

## 写自己的小说

你需要先改这些文件：

- `state_db/characters.json`：角色卡与当前状态
- `state_db/world_lore.json`：世界规则
- `state_db/plot_timeline.json`：当前总摘要、最近章节、伏笔
- `plot/vol1/outline.md`：第一卷大纲
- `plot/vol1/act1.md`：每章节拍
- `agents/*.md`：如果你的题材不同，可以调整 Agent 规则

然后生成章节：

```bash
python -m engine.main_orchestrator --chapter 1
```

常用参数：

- `--outline "..."`：直接传入本章大纲，不从 plot 读取。
- `--no-state-update`：只保存正文，不更新 `state_db/`；适合回修旧章。
- `--no-director`：跳过 Director，只让 Writer 写。
- `--no-patch-revision`：Critic 不通过时禁用局部 patch，直接完整修订。
- `--no-archivist-evidence`：Archivist 使用整章正文，不使用证据段落裁剪。
- `--strict-quality`：Quality Gate 出现 ERROR 时中断保存。
- `--push-github`：生成成功后只提交并推送本章正文。

## 目录结构

```text
agents/       Agent 系统提示词
engine/       Python 编排引擎
state_db/     动态状态库
plot/         分卷大纲和章节节拍
chapters/     生成后的正文
summary/      章节摘要
writing/      写作规范/参考
```

## 注意

- 不要把 `.env`、真实 API key、私人正文备份提交到公开仓库。
- 公开模板默认只包含示例状态和示例大纲，不包含任何私有小说正文。
- 这是 OpenAI SDK 兼容接口；只要服务支持 `/v1/chat/completions` 一般都能用。
