# 第三方组件和分发说明

本项目自带的 LICENSE 是 MIT。Python、Tcl/Tk、PortAudio、NumPy、Pillow、Google Gen AI SDK、可选的 Faster-Whisper 和它们的依赖各有许可证。打包脚本把构建环境中安装包自带的许可证和声明汇总为 THIRD_PARTY_NOTICES.txt。可执行文件夹中的其他许可证也应一并保留。

公开发版前需要作者核实下列事项。

- 确认原项目贡献者和语音输入图标的权属及再分发许可。
- 核对 CPython、Tcl/Tk、PortAudio、运行库及 PyInstaller 实际捆绑的文件和许可证。补齐安装包元数据之外的版权声明。
- 核对 PyAV 轮子附带的 FFmpeg 二进制所启用的组件、实际 GPL/LGPL 条款、对应源码和重新链接要求。向公众提供 ZIP 前完成相应义务。
- 核对 CTranslate2、ONNX Runtime、Hugging Face 及各自 Windows 二进制依赖的声明。发行 ZIP 不附带语音识别权重。模型下载前请查阅对应模型仓库的许可。
- Gemini 是第三方服务。软件许可证不授予服务使用权、商标使用权、配额或兼容性保证。
