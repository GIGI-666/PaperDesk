# PaperDesk 1.0 开发指南

## 从哪里开始

安装方法见[根目录 README](../README.md)。进入项目根目录后，双击 `start.bat`，也可在 PowerShell 中运行下面的命令。

```powershell
.\.venv\Scripts\python.exe -m 程序.litmgr
```

## 目录与代码分层

| 项目根目录下的位置 | 用途 |
| --- | --- |
| 程序/litmgr/ | 桌面程序、界面资源和数据库迁移 |
| 文献库/ | 本项目使用的 SQLite 数据库、论文附件、卡片和数据库备份 |
| 运行数据/ | 界面设置、运行日志和阅读缓存 |
| 论文翻译技能/ | 技能源码、打包文件及使用说明 |
| 开发维护/工具/ | 环境自检、技能打包、图标与快捷方式工具 |
| 开发维护/planning/ | 数据设计、模块清单、维护约定和开发日志 |

程序分为 `ui → services → storage → core`，`importers` 只依赖 `core`。窗口通过服务访问数据，SQL 由存储层维护。`services/app_context.py` 创建并连接各仓库和服务。服务修改数据后发布 `Events` 事件，窗口订阅相关事件并在关闭时取消订阅。各模块的职责见[模块清单](planning/03_模块清单.md)。

| 要改的行为 | 从哪里入手 |
| --- | --- |
| 阅读与译文渲染 | 公式、表格和样式在 `ui/markdown_page.py`；缓存读写在 `ui/markdown_cache.py`。滚动和缩放由 `ui/md_viewer.py` 管理，浏览器导航规则在 `ui/reading_web.py`。 |
| 备份能否恢复 | `storage/backup_store.py` 校验 SQLite 副本和表结构。`services/backup_service.py` 负责保留策略、恢复和回退。 |
| 论文文件配对或导入决策 | 配对规则在 `importers/file_pairing.py`，按勾选项汇总字段和逐篇提交的逻辑在 `services/import_service.py`。桌面向导与技能导入共用服务。 |

## 改动数据或界面时

- 多步写入放入同一个 `Database.transaction()` 中，中途失败时一起回滚。增加数据表，在 `程序/litmgr/storage/migrations/` 添加下一序号的 SQL 文件。已有迁移的编号和内容应保留。升级及恢复流程见[数据库设计](planning/02_数据库设计.md)。
- 标题和 arXiv 编号等字段通过 `role` 识别。用户可更改字段名；已归档字段仍可关联已有数据。新增字段类型时同时核对 `core/field_types.py` 和 `ui/field_widgets.py`。
- 搜索结果只装载列表、排序和筛选所需的字段，完整记录通过 `papers.get()` 读取。窗口布局保存在 `AppConfig.ui_state`，阅读进度保存在文献库的阅读历史中。
- 公共接口及新增 Python 模块写中文说明。结构或运行入口变化后，同时更新对应文档。具体要求见[编码注释规范](planning/05_编码注释规范.md)。

## 验证改动

在项目根目录运行环境和静态检查。

```powershell
.\.venv\Scripts\python.exe ".\开发维护\工具\check_env.py"
.\.venv\Scripts\python.exe -m pyflakes ".\程序\litmgr"
```

每次按改动准备所需的小样和回归用例，放在项目根目录之外、本次创建的临时目录。桌面入口按源码位置打开同项目的文献库，涉及导入、删除、恢复或迁移的测试应在临时项目副本中运行，使用合成数据或完整的库副本。离屏界面测试可在单独的 PowerShell 窗口中设置以下变量。

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = 'C:/Windows/Fonts'
$env:QTWEBENGINE_CHROMIUM_FLAGS = '--no-sandbox --disable-gpu'
```

在临时目录运行相关用例，检查失败原因和实际结果；结束后关闭测试进程，核对路径后清理本次生成的脚本、样本、缓存和截图。把测试范围、结果及未验证项记入[开发日志](planning/07_开发日志.md)。正常桌面操作使用新的 PowerShell 窗口，或直接双击启动器。

## 维护文献库、技能与图标

`文献库/db/litmgr.db` 保存论文记录、字段和笔记；论文的 PDF、翻译、卡片及附件位于 `文献库/papers/`。程序内备份与恢复操作针对数据库。需要保留论文文件时，关闭 PaperDesk 后复制整个 `文献库/`。配置、日志及缓存的用途见[运行与维护说明](planning/06_运行与维护说明.md)。

[论文翻译技能](../论文翻译技能/)含技能说明及可编辑源码。变更导入或打包流程后，在临时副本中验证完整的单篇交付和导入流程，核对论文编号、文件数量和哈希，然后重建技能 ZIP。图标源文件是 `程序/litmgr/assets/app-icon.svg`。在项目根目录执行对应的维护命令。

```powershell
.\.venv\Scripts\python.exe ".\开发维护\工具\package_skill.py"
.\.venv\Scripts\python.exe ".\开发维护\工具\build_icon.py"
.\.venv\Scripts\python.exe ".\开发维护\工具\create_shortcut.py"
```

快捷方式记录本机项目路径，移动目录或换电脑后重新生成。提交与同步范围按根目录[项目协作约定](../AGENTS.md)执行。
