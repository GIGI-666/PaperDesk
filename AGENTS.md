# 项目协作约定

## 用户和范围

- 用通俗中文交流。仅审查时不改代码；仅优化时不改变功能；重大功能改动先给方案确认。
- 分层为 `ui → services → storage → core`，`importers` 只依赖 `core`。遵循 `planning/` 中的模块与注释规范。
- 新 Python 模块和公共接口写中文说明；修 bug 在 `tests/test_regressions.py` 补回归测试，结构变动同步文档。

## PaperDesk 的仓库与数据

PaperDesk 从 litmgr 的旧版分出，目标仓库为 `https://github.com/GIGI-666/PaperDesk`。GitHub 首次建仓、上传按用户安排办理。PaperDesk 的实际库固定在本项目的 `文献库/`，配置、日志和缓存位于 `运行数据/`。原项目和全局已安装的翻译技能仍由原项目维护。

完成相关任务时：

1. 检查 Git 状态和远程分支，保留他人的未提交工作。同步 PaperDesk 时核对 `gh api user` 为 GIGI-666，origin 为 `https://github.com/GIGI-666/PaperDesk.git`。
2. 程序有代码修改时运行 `pytest -q` 和 `pyflakes litmgr tests`；技能脚本或分享工具有修改时也做相应验证。Windows 离屏测试设置 `QT_QPA_PLATFORM=offscreen`、`QT_QPA_FONTDIR=C:/Windows/Fonts`、`QTWEBENGINE_CHROMIUM_FLAGS=--no-sandbox --disable-gpu`。
3. PaperDesk 的技能标识为 `paperdesk-translate-package`，可编辑版本位于 `skill/paper-translate-package/`。修改后用 `scripts/package_skill.py` 重建 PaperDesk 的 ZIP，同时更新使用说明。
4. `shared_library/` 是分出项目时带来的分享快照。用户要求分享本项目业务数据时，用 `scripts/snapshot_library.py` 从本项目的 `文献库/` 只读生成新副本并核验。保留历史快照，避免以新建空库覆盖旧快照，或用快照覆盖用户的实际库。
5. 更新快照时保留原始文件字节，遵守 `.gitattributes`；排除运行锁、WAL/SHM/journal、日志、缓存、虚拟环境和凭据。只修改新生成的分享副本，不重写原论文文件。递归移动/删除前先核对绝对路径，仅操作本任务创建且位于预期目录的副本。
6. 若论文数、文件数或字段数改变，同步 README 的快照概况及必要教程。检查快照清单与 Git 实际入库字节哈希一致。
7. 提交并正常推送到 `origin`。当前默认分支为 `master`；用户指定分支/PR 流程时按其要求，不强制推送，不覆盖远端协作者提交。若远程账号、地址或权限不符，先报告具体情况。
8. 推送后核对远端提交和关键文件，明确说明代码、技能、数据各自是否已同步。若实际库不可访问或未保存输入无法取得，不声称已更新全部数据，也不要用空库替代已有快照。

应用在本机保存日常数据。用户要求同步时，只向 PaperDesk 仓库执行；提交时排除本机运行数据与凭据。

## 开发入口

- 安装、使用和协作者访问：`README.md`。
- 分层、数据、测试、技能维护：`DEVELOPMENT.md`。
- 模块、迁移、运行维护：`planning/03_模块清单.md`、`planning/02_数据库设计.md`、`planning/06_运行与维护说明.md`。
