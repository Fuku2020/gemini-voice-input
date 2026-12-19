<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="Gemini Voice Input — 把 Google Gemini 实时语音识别变成 Windows 全局输入法，支持 Alt+E 开口、实时声波与边说边纠错、Enter 上屏、Esc 取消">
</p>

<p align="center">
  <a href="https://github.com/Fuku2020/gemini-voice-input/releases/latest"><strong>下载 Windows 绿色版</strong></a> &nbsp;·&nbsp; <a href="#获取免费-api-key">免费 API Key 教程</a> &nbsp;·&nbsp; <a href="#快速开始">快速开始</a> &nbsp;·&nbsp; <a href="#每日-1300-次免费三级兜底">免费额度链路</a> &nbsp;·&nbsp; <a href="#关于作者与联系">关于与联系</a>
</p>

---

**Gemini Voice Input** 把 Google Gemini 实时语音识别变成你的 Windows 全局语音输入法。在微信、浏览器、IDE、Word 或任何输入框里，按下 `Alt+E` 即可直接开口说话——屏幕浮现不抢焦点的轻量胶囊，边说边出字并随语境自动纠错，按 `Enter` 自动上屏并恢复原剪贴板，按 `Esc` 随时取消。

<p align="center">
  <img src="./assets/readme/capsule-themes.png" width="100%" alt="4 套原生悬浮胶囊皮肤实拍：极简纯白单行态、深空灵动岛自动向上换行长高态、超迷你胶囊红点呼吸态、冰川流光清透蓝调态">
</p>

- **极简交互 & 零尾音截断（v1.2.1 修复）**：`Alt+E` 开始说话 → 实时预览与动态纠错 → 说完随时按 `Enter` 自动等云端完整定稿后上屏并恢复原剪贴板（保留 0.22 秒尾音缓冲、杜绝半截截断，`Esc` 取消）
- **不抢焦点**：采用原生 `WS_EX_NOACTIVATE` 分层悬浮窗，说话全程光标稳留原窗口，文字增多时自动向上平滑换行长高
- **长语音防假死（v1.2.0 新增）**：连续口述超过 **45 秒**自动按自然停顿分段转写，并为每次云端请求加上 **25 秒强超时**，卡顿时立刻自动切备用模型，告别长段语音转圈假死
- **切窗永不丢字 & 全局一键找回（v1.2.0 新增）**：转写完成 **100% 先落盘历史记录**；中途切换窗口或点 `✕` 收起悬浮框绝不乱粘贴，自动保底存入剪贴板并弹出防丢轻提示，随时按 **`Alt+Shift+E`** 或点托盘置顶 **「复制上次转写结果」** 一键找回
- **断网失败录音保底重试（v1.2.0 新增）**：极端断网或云端全部超时时自动在本机缓存最近一次失败录音，点击提示条或托盘 **「重新转写上次失败录音」** 即可一键重转，再长的口述也不用白说
- **四套皮肤**：极简纯白、深空灵动岛、超迷你胶囊、冰川流光，支持自由拖拽并记住位置

---

## 快速开始

### 方式一：Windows 绿色免安装版（推荐，小白 3 步上手）

适合不想折腾环境的用户，解压即用：绿色免安装版使用云端实时识别，无需下载离线模型。

1. **下载解压运行**：前往 [Releases 最新版本](https://github.com/Fuku2020/gemini-voice-input/releases/latest) 下载 `GeminiVoiceInput-win64-v*.zip`（可选用同页 SHA-256 校验完整性），解压到有写入权限的文件夹，保留 `_internal`、`distribution.json` 和许可证文件，双击 **`GeminiVoiceInput.exe`**。
2. **填入免费 API Key**：右键系统托盘图标进入 **设置中心 → 引擎与高级**，粘贴从 [Google AI Studio](https://aistudio.google.com/apikey) 免费申请的 API Key 并保存（下方提供 1 分钟手把手教程和一键给 AI 助手代配的提示词）。
3. **随处开口上屏**：切到微信、浏览器、文档或任意输入框，按 **`Alt+E`** 开口说话，按 **`Enter`** 自动上屏；若中途切走窗口，结果已自动保底进剪贴板，按 `Ctrl+V` 或 **`Alt+Shift+E`** 即可随时找回。

> **老用户无损一键升级（v1.0.0 / v1.1.0 / v1.2.0 → v1.2.1）**：右键托盘打开 **设置中心 → 引擎与高级**，看到侧边栏 **`新版本 v1.2.1 ↑`** 徽章后点击 **「一键升级」** 即可自动完成更新，**100% 保留**你的 API Key、悬浮窗设置、转写历史与已下载的本地离线模型（`v1.0.0` 旧版若尚未开启更新源，只需在 `.env` 添加 `UPDATE_REPO=Fuku2020/gemini-voice-input` 后重启，或解压新版后将原目录的 `.env`、`ui_settings.json`、`history.json`、`quota_state.json` 和 `local_models` 复制过去即可）。

### 方式二：从源码运行

前置环境：Windows 64 位系统与 Python 3.12。

```powershell
git clone https://github.com/Fuku2020/gemini-voice-input.git
cd gemini-voice-input
.\scripts\install.bat
```

安装完成后，日常双击 **`scripts\启动语音输入.bat`** 或 **`scripts\静默启动语音输入.vbs`**（或直接运行 `python app.py`）即可在托盘常驻运行。你的个人 `.env`、`history.json`、`ui_settings.json`、`local_models/` 等运行期数据继续保留在仓库根目录，老用户升级无缝兼容。

---

## 获取免费 API Key

云端实时识别使用 Google AI Studio 免费层即可直接跑满每日 1,300 次额度，无需绑定付费卡。你可以自己 1 分钟领完，也可以把现成提示词发给任意 AI 助手带你配好。

### 方式 A：自己动手（1 分钟）

1. 打开 [Google AI Studio API Key 页面](https://aistudio.google.com/apikey) 并登录你的 Google 账号。
2. 点击页面上的 **Create API key** 生成新密钥并复制（形如 `AIza...`）。
3. 右键 Windows 右下角托盘图标打开 **设置中心 → 引擎与高级**，粘贴到「Google AI Studio API Key」框中并点击 **保存并立即生效**，即可切到任意输入框按 `Alt+E` 开说。

### 方式 B：懒人神器（一键复制发给你的 AI 助手带你配）

如果你不熟悉申请 API Key 或本地网络代理配置，直接点击下方代码块右上角的 **复制** 按钮，发给你常用的 AI 助手（豆包、ChatGPT、Claude、Cursor 等），让它一步步陪你完成：

```text
我正在首次配置 Windows 开源语音输入法 Gemini Voice Input
（https://github.com/Fuku2020/gemini-voice-input）。
请用通俗易懂的大白话，一步一步带我完成以下 4 件事
（每次只给 1 个简短步骤，等我回复结果后再给下一步）：

1. 打开 Google AI Studio（https://aistudio.google.com/apikey）
   免费创建 Gemini API Key，并确认免费层可用；
2. 把 API Key 填进托盘「设置中心 → 引擎与高级」并点击保存；
3. 若打不开网页或按 Alt+E 提示网络连不上，帮我排查本机代理端口，
   并教我把 HTTPS_PROXY 填进程序同目录的 .env 文件；
4. 指导我打开记事本按 Alt+E 说一句话、按 Enter 上屏验收。

现在请先给我第 1 步的操作指引。
```

---

## 每日 1,300 次免费三级兜底

基于 Google AI Studio 免费层每日额度，程序内置三级自动轮换与两段式智能冷却策略，日常高频语音输入无需手动切换模型：

<p align="center">
  <img src="./assets/readme/quota-routing.svg" width="100%" alt="每日 1,300 次免费三级自动兜底链路：Gemini Transcribe 1（300次/天）到 3.5 Flash-Lite（500次/天）到 3.1 Flash-Lite（500次/天），以及可选 Faster-Whisper 本地离线模型">
</p>

- **实时流式识别 + 动态纠错**：首选 `gemini-transcribe-live-1`（300 次/天），边说边出字并根据后续语义实时修正前文同音词与标点。
- **两段式限流保护**：某模型首次触发 429 限流时先短冷却再自动尝试回切主力；再次触发则当日自动切往下一梯队（`3.5 Flash-Lite` 500 次/天 → `3.1 Flash-Lite` 500 次/天），整天不断线。
- **按需启用本地离线（默认 0 MB）**：默认不附带、不下载任何离线权重，保持程序极简轻量；如需断网兜底或纯本地识别，可在设置中心一键下载 **Faster-Whisper**（Base ~145 MB / Small ~480 MB）。本地离线兜底可在源码版中一键安装，保持源码用户的离线能力。

---

## 现代设置中心

右键系统托盘图标即可打开本地设置中心，所有外观与引擎参数可视化调节并即时生效：

<p align="center">
  <img src="./assets/readme/showcase-settings.png" width="100%" alt="Gemini Voice Input 设置中心外观与悬浮窗界面：实时交互预览舞台、4 套主题切换、宽高与字号滑块及图形化快捷键录入">
</p>

- **实时交互预览舞台**：在浅色、深色、壁纸三种背景下实时预览单行/展开态，微调胶囊宽度、高度、展开高度与字号，并支持桌面真机试看。
- **图形化自定义快捷键**：点击录入任意组合键（如 `Alt+E`、`Ctrl+Shift+Space` 或单键 `F9`），无需手动改配置文件。
- **防丢字历史时间轴（默认 1,000 条）**：每次转写都会**先自动落盘保存**到按日期分组的历史时间轴，支持关键词全文检索、按单日快选与**精确到每分钟的时间段筛选**。如果转写中途切换了窗口或收起了悬浮框，程序会自动把完整结果存入剪贴板并弹出防丢提示条，切回直接 `Ctrl+V`，也可随时按 `Alt+Shift+E` 或右键托盘一键 **「复制上次转写结果」**。
- **失败录音应急保底**：若遇网络中断或云端模型全部超时，刚录制的音频会自动暂存在本机 `.recovery/` 缓存中（不上传、不泄露），点击提示条或托盘 **「重新转写上次失败录音」** 即可一键恢复，告别长段白说。
- **自定义存储与留存策略**：在历史页顶部可随时展开留存面板，查看实时条数与文件体积，按需自由调节最长保存天数（默认 365 天）、最多保存条数（默认 1,000 条）和最大文件大小（默认 20 MB），三项均支持设为不限。

<p align="center">
  <img src="./assets/readme/showcase-engine.png" width="100%" alt="Gemini Voice Input 引擎与高级界面：今日 1,300 次免费额度监控与重置倒计时、三种识别模式切换及按需本地离线模型安装">
</p>

- **今日额度可视化监控**：直观显示各模型当日已用/剩余次数，以及距离太平洋时间午夜重置的实时倒计时。
- **三种识别模式随切**：支持「实时流优先」「润色批处理（适合长段落去口癖补标点）」「纯本地离线（零网络、零 Key）」。
- **软件内一键升级**：开启更新源后支持应用内查看更新说明并一键升级，升级过程 **100% 保留**个人 API Key、悬浮窗设置、转写历史与已下载的本地离线模型。

---

## 常用操作速查

| 操作 / 场景 | 默认方式 | 说明 |
| --- | --- | --- |
| 开始 / 结束录音 | `Alt+E` | 可在设置中心改为任意组合键或 `F1`–`F12` |
| 确认并立即上屏 | `Enter` 或点击胶囊 `✓` | 自动粘贴到当前光标处，并恢复原剪贴板 |
| 取消本次录音 / 收起后台 | `Esc` 或点击胶囊 `✕` | 录音中取消本次录音；转写中点击 `✕` 可收起至后台继续转写，完成后防丢提醒 |
| 一键复制上次转写 | `Alt+Shift+E` 或右键托盘置顶项 | 随时把最新一条转写结果复制到剪贴板，切回目标窗口直接 `Ctrl+V`（热键可在设置中心自定义） |
| 重试上次失败录音 | 点击防丢提示条或右键托盘 | 断网或全模型超时后，用本机 `.recovery/` 暂存音频一键重转，无需重新再说 |
| 展开 / 收起全文 | 双击胶囊或点击展开箭头 | 文字增多时默认自动向上换行长高 |
| 检索历史转写 | 托盘 → 查看全部转写历史 | 默认保存 1,000 条，支持按天/精确到分钟筛选、自定义留存上限与一键复制 |
| 开机自启 | 设置中心开关 | 使用当前 Windows 用户启动文件夹，随时可关 |

---

## 隐私、本机数据与更新

- **本地数据存储**：API Key（`.env`）、悬浮窗外观、转写历史时间轴（默认留存 1,000 条 / 365 天 / 20 MB，可自定义或设为不限）、配额统计与按需下载的离线模型（`local_models`）均仅保存在本机程序目录，不上传至任何第三方服务器。
- **云端与离线边界**：云端模式仅向 Google 发送转写所需的音频与身份验证信息（用量与规则以 Google AI Studio 当前政策为准）；若希望音频完全留在本机，切至**纯本地离线模式**即可。
- **软件更新说明**：程序默认对接官方 GitHub Releases（`Fuku2020/gemini-voice-input`），支持在设置中心查看更新说明并一键无损升级（也可在 `.env` 中通过 `UPDATE_REPO` 或 `UPDATE_FEED_URL` 自定义更新源）。绿色版仅安装通过 SHA-256 校验的完整包，升级过程 **100% 保留**个人密钥、设置、历史与离线模型，且在启动验证失败时自动回滚至旧版。

<details>
<summary>更新意外中断时的手动恢复说明</summary>

1. 先确认旧程序与替换程序均已完全退出。
2. 保留目录中的 `.gvi-update-*` 暂存目录以备核对，确认程序文件恢复正常后再移除 `.gvi-update-active`。
3. 若不确定哪些程序文件发生变动，可将原版绿色 ZIP 解压到新目录，再把原目录下的 `.env`、`ui_settings.json`、`history.json`、`quota_state.json` 及 `local_models` 复制过去即可。

</details>

---

## 关于作者与联系

<table>
  <tr>
    <td width="72" align="center" valign="middle"><img src="./assets/shensuan_logo.png" width="48" alt="深算AI 官方 Logo"></td>
    <td><strong>深算AI · 远山</strong> 开发与维护 · 问题反馈与技术交流欢迎通过 Issue 或微信联系<br>联系微信：<code>_yshan001</code> &nbsp;·&nbsp; 相关产品：<a href="https://api.yuanshancrm.asia">DeepSuan API</a> · <a href="https://eaquant.io">DeepSuan Quant</a></td>
  </tr>
</table>

<p>
  <img src="./assets/wechat_yuanshan.jpg" width="196" alt="远山联系微信 _yshan001 二维码">
</p>

---

## 项目目录结构

```text
gemini-voice-input/
├── .github/                  # GitHub Actions 自动化测试与 Windows 发版工作流
├── assets/                   # 应用图标（voice_input.ico）与文档视觉资源
├── docs/                     # 版本更新日志（RELEASE_NOTES.md）与第三方许可说明
├── packaging/                # PyInstaller 打包配置（.spec、构建依赖与绿色版替换脚本）
├── scripts/                  # 本地安装、一键启动脚本与发布包构建工具
├── src/gemini_voice_input/   # 核心应用源码与 HTML5 设置中心界面
├── tests/                    # 全量自动化单元测试
├── .env.example              # 环境变量配置模板
├── .gitignore                # 隐私与本机运行期文件忽略规则
├── app.py                    # 根目录兼容启动入口（兼容快捷方式与开机自启）
├── LICENSE                   # MIT 开源许可
├── README.md                 # 项目主页说明
└── requirements.txt          # 源码运行依赖
```

---

## 许可证

本项目基于 [MIT License](LICENSE) 开源。版本更新日志见 [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)，第三方依赖与分发许可说明见 [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md)。
