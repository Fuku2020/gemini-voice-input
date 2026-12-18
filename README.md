<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="Gemini Voice Input — 把 Google Gemini 实时语音识别变成 Windows 全局输入法，支持 Alt+E 开口、实时声波与边说边纠错、Enter 上屏、Esc 取消">
</p>

<p align="center">
  <a href="https://github.com/Fuku2020/gemini-voice-input/releases/latest"><strong>下载 Windows 绿色版</strong></a> &nbsp;·&nbsp; <a href="https://aistudio.google.com/apikey">免费获取 Gemini API Key</a> &nbsp;·&nbsp; <a href="#快速开始">快速开始</a> &nbsp;·&nbsp; <a href="#每日-1300-次免费三级兜底">免费额度链路</a> &nbsp;·&nbsp; <a href="#隐私本机数据与更新">隐私与更新</a>
</p>

---

**Gemini Voice Input** 把 Google Gemini 实时语音识别变成你的 Windows 全局语音输入法。在微信、浏览器、IDE、Word 或任何输入框里，按下 `Alt+E` 即可直接开口说话——屏幕浮现不抢焦点的轻量胶囊，边说边出字并随语境自动纠错，按 `Enter` 自动上屏并恢复原剪贴板，按 `Esc` 随时取消。

<p align="center">
  <img src="./assets/readme/capsule-themes.png" width="100%" alt="4 套原生悬浮胶囊皮肤实拍：极简纯白单行态、深空灵动岛自动向上换行长高态、超迷你胶囊红点呼吸态、冰川流光清透蓝调态">
</p>

- **极简交互**：`Alt+E` 开始说话 → 实时预览与动态纠错 → `Enter` 自动粘贴上屏（`Esc` 取消）
- **不抢焦点**：采用原生 `WS_EX_NOACTIVATE` 分层悬浮窗，说话全程光标稳留原窗口，文字增多时自动向上平滑换行长高
- **四套皮肤**：极简纯白、深空灵动岛、超迷你胶囊、冰川流光，支持自由拖拽并记住位置

---

## 快速开始

### 方式一：Windows 绿色免安装版（推荐）

适合不想折腾环境的用户，解压即用：绿色免安装版使用云端实时识别，无需下载离线模型。

1. 前往 [Releases 最新版本](https://github.com/Fuku2020/gemini-voice-input/releases/latest) 下载 `GeminiVoiceInput-win64-v*.zip`（可选使用同页 SHA-256 校验值核对完整性）。
2. 将整个压缩包解压到有写入权限的文件夹，保留目录内的 `_internal`、`distribution.json` 和许可证文件，双击运行 **`GeminiVoiceInput.exe`**。
3. 右键系统托盘图标进入 **设置中心 → 引擎与高级**，填入从 [Google AI Studio](https://aistudio.google.com/apikey) 免费申请的 API Key。
4. 切换到任意输入框，按下 `Alt+E` 开口说话，按 `Enter` 完成上屏。

### 方式二：从源码运行

前置环境：Windows 64 位系统与 Python 3.12。

```powershell
git clone https://github.com/Fuku2020/gemini-voice-input.git
cd gemini-voice-input
.\install.bat
```

安装完成后，日常双击 **`启动语音输入.bat`** 或 **`静默启动语音输入.vbs`** 即可在托盘常驻运行。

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
- **防丢字保护**：自动保留最近 **20 条**转写记录，支持关键词搜索与一键复制；上屏完成后自动恢复原剪贴板内容，不覆盖你原本复制的文本。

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
| 取消本次录音 | `Esc` 或点击胶囊 `✕` | 立即隐藏胶囊，不写入任何文字 |
| 展开 / 收起全文 | 双击胶囊或点击展开箭头 | 文字增多时默认自动向上换行长高 |
| 找回漏贴文字 | 托盘 → 设置中心 → 最近转写 | 自动保存最近 20 条记录，一键复制 |
| 开机自启 | 设置中心开关 | 使用当前 Windows 用户启动文件夹，随时可关 |

---

## 隐私、本机数据与更新

- **本地数据存储**：API Key（`.env`）、悬浮窗外观、最近 20 条转写历史、配额统计与按需下载的离线模型（`local_models`）均仅保存在本机程序目录，不上传至任何第三方服务器。
- **云端与离线边界**：云端模式仅向 Google 发送转写所需的音频与身份验证信息（用量与规则以 Google AI Studio 当前政策为准）；若希望音频完全留在本机，切至**纯本地离线模式**即可。
- **软件更新说明**：检查更新默认关闭。如需开启应用内检查与升级，可在程序旁的 `.env` 中配置 `UPDATE_REPO=Fuku2020/gemini-voice-input`（或通过 `UPDATE_FEED_URL` 指定 HTTPS 清单）。绿色版仅安装通过 SHA-256 校验的完整包，且在启动验证失败时自动回滚至旧版。

<details>
<summary>更新意外中断时的手动恢复说明</summary>

1. 先确认旧程序与替换程序均已完全退出。
2. 保留目录中的 `.gvi-update-*` 暂存目录以备核对，确认程序文件恢复正常后再移除 `.gvi-update-active`。
3. 若不确定哪些程序文件发生变动，可将原版绿色 ZIP 解压到新目录，再把原目录下的 `.env`、`ui_settings.json`、`history.json`、`quota_state.json` 及 `local_models` 复制过去即可。

</details>

---

## 关于作者与联系

本项目由 **深算AI · 远山** 开发与维护。如在使用中遇到问题、有功能建议或希望交流技术，欢迎通过 Issue 或微信联系：

- 联系微信：`_yshan001`
- 相关产品：[DeepSuan API](https://api.yuanshancrm.asia) · [DeepSuan Quant](https://eaquant.io)

<p>
  <img src="./assets/wechat_yuanshan.jpg" width="196" alt="远山联系微信 _yshan001 二维码">
</p>

---

## 许可证

本项目基于 [MIT License](LICENSE) 开源。第三方依赖与分发许可说明见 [THIRD_PARTY.md](THIRD_PARTY.md)。
