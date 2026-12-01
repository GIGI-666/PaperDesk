# PaperDesk 项目协作约定

## 开发范围

- 用通俗中文交流。仅审查时不改代码，仅优化时保持既有功能。重大功能改动先确认方案。
- 在本机 PaperDesk 项目目录维护当前版本，根目录的 `start.bat` 是日常启动入口。保留正在使用的文献库和设置。
- 应用源码位于 `程序/litmgr/`，遵循 `ui → services → storage → core` 分层，`importers` 仅依赖 `core`。新 Python 模块与公共接口使用中文说明。模块和编码约定见 `开发维护/planning/`。
- 版本信息以 `pyproject.toml`、应用包和软件“关于”窗口为准，发布新版本时须一并核对。

## 项目目录

- `文献库/` 存放 PaperDesk 的实际数据库和论文文件，`运行数据/` 存放本机配置、日志与阅读缓存。应用的备份与恢复服务于该文献库。
- `论文翻译技能/` 包含独立技能 `paperdesk-translate-package` 的源码、ZIP 和使用说明。修改后运行 `开发维护/工具/package_skill.py` 重建安装包。原文献管理系统及其已安装技能单独维护。
- `开发维护/工具/` 存放日常维护工具，`开发维护/DEVELOPMENT.md` 是开发入口。

## 验证与开发日志

- 针对改动验证正常入口和受影响的业务流程。回归、界面、导入和迁移验证使用临时目录和合成样本。Windows 离屏验证可设置 `QT_QPA_PLATFORM=offscreen`、`QT_QPA_FONTDIR=C:/Windows/Fonts`、`QTWEBENGINE_CHROMIUM_FLAGS=--no-sandbox --disable-gpu`。
- 验证结束后清理本次测试脚本、样本、数据库、截图和缓存。开发过程统一记入 `开发维护/planning/07_开发日志.md`，按日期记录版本、修改内容、实际验证结果及遗留问题。对外使用说明随现行功能更新。

## GitHub

- 本机修改保存在 PaperDesk 项目中。GitHub 由用户之后上传，目标仓库为 GIGI-666/PaperDesk。推送按用户当次指示执行。
- 保留其他人的未提交工作。个人文献库、运行数据、虚拟环境和凭据排除在版本控制之外。
