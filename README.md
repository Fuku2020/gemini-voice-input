# Gemini Voice Input

Windows 全局语音输入。按快捷键开始录音，看到悬浮窗后可按 Enter 完成转写，或按 Esc 取消。支持 Gemini 云端模式和按需下载的本地离线模式。

## Windows 绿色版

下载发行页中的 `GeminiVoiceInput-win64-v<版本>.zip`。有校验值时，可用 PowerShell 的 `Get-FileHash -Algorithm SHA256 <ZIP 路径>` 核对。解压整个目录到自己有写入权限的位置，然后运行 `GeminiVoiceInput.exe`。请保留 `_internal`、`distribution.json` 和许可证文件。

从托盘进入设置中心。在「引擎与高级」里填写 Gemini API Key，或选择并下载离线模型。默认快捷键为 Alt+E，可在设置中心修改。「开机启动」开关使用当前 Windows 用户的启动文件夹。

## 从源码运行

在 Windows 安装 64 位 Python 3.12，在项目目录运行 `install.bat`。也可以先执行 `python -m venv .venv`，再运行 `.venv\Scripts\python.exe -m pip install -r requirements.txt`。日常双击 `启动语音输入.bat` 或 `静默启动语音输入.vbs` 即可。

若选择离线模式，首次下载模型需要网络。模型会保存在程序旁的 `local_models`，绿色版已包含运行引擎。发行包不附带离线模型和 VAD 权重。绿色版使用整段音频做本地识别。

## 检查与安装更新

更新默认关闭。在程序旁的 `.env` 配置 `UPDATE_REPO=owner/repo`，或用 `UPDATE_FEED_URL=https://example.invalid/version.json` 指定自己的清单。两者都填时优先读取自定义清单。清单和下载地址需要 HTTPS，不支持在地址中附带账户、密码或查询参数。自定义清单的下载地址必须和清单使用同一主机名。绿色版只安装能校验 SHA-256 的完整安装包。正式版忽略预发布版本。

启动时检查一次。也可打开「引擎与高级 → 版本与软件更新」手动检查、查看更新说明并升级。升级会临时退出程序，正在录音或转写时会等待你结束后再重试。新程序正常启动后可从托盘重新打开设置中心。

- 源码模式需要干净的 Git 工作区、已配置的跟踪分支和项目自己的 `.venv`。只接受上游可快进且版本号一致的更新。依赖档变化时在该虚拟环境增量安装。新版启动失败时尝试恢复原提交和依赖。
- 绿色版只替换发行清单中由程序管理的文件。配置、历史、模型和其他自建文件留在原处。程序文件有手动改动时会取消覆盖。启动验证失败时尝试恢复旧程序。
- 若更新被断电或强制中断，先确认旧程序和替换程序都已退出。保留 `.gvi-update-*` 暂存目录供恢复，核对并恢复程序文件后再移除 `.gvi-update-active`。如果不确定修改了哪些文件，可以将原版 ZIP 解压到另一个目录，再复制自己的数据过去。不要直接覆盖仍在运行的程序目录。

## 本机数据

源码模式将 `.env`、悬浮窗设置、转写历史、配额记录、日志和模型保存在项目目录。绿色版把这些资料保存在可执行文件旁。日志、浏览器配置和模型缓存不进入 Git 或安装包。云端模式会向 Google 发送转写所需的音频和身份验证信息。需要音频留在本机时，请选纯离线模式。用量和计费以 Google AI Studio 当前规则为准。

## 构建与发版

用 64 位 Windows Python 3.12 安装 `requirements-build.txt` 后运行以下命令。

```powershell
python -m unittest discover -s tests -v
python -m PyInstaller --noconfirm --clean gemini-voice-input.spec
python scripts/package_release.py --tag v1.0.0
```

本机产物在 `dist/release`，包括 ZIP、SHA-256 文件和 `version.json`。本机清单没有公开下载地址。发版前核对 [第三方分发说明](THIRD_PARTY.md)，更新 `version.py` 和 `RELEASE_NOTES.md`。发行工作流只接受与代码中版本完全相符的 `vX.Y.Z` 标签。手动运行时需指定已存在的标签。工作流会先测试和打包，再把 ZIP 和清单交给有发布权限的任务。

项目许可证为 [MIT](LICENSE)。第三方依赖适用各自的许可证。
