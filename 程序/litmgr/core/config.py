"""PaperDesk 的项目目录和应用配置。

【作用】按源码位置定位文献库，在项目的运行数据目录保存备份和界面偏好。
【依赖】仅标准库。
【被谁调用】桌面启动流程、主窗口及项目工具。
【扩展点】新增全局设置项时在 AppConfig 增加字段即可。
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock

_SAVE_LOCK = Lock()  # Windows 上同时替换同一个目标文件会产生共享冲突。


def project_root() -> Path:
    """返回当前这份 PaperDesk 源码所在的项目根目录。"""
    return Path(__file__).resolve().parents[3]


def library_dir() -> Path:
    """返回当前项目专用的文献库目录。"""
    return project_root() / "文献库"


def config_dir() -> Path:
    """返回当前项目存放设置、日志和阅读缓存的目录。"""
    return project_root() / "运行数据"


@dataclass
class AppConfig:
    """全局配置。"""

    auto_backup: bool = True                     # 启动时自动备份
    backup_keep: int = 10                        # 最多保留几份自动备份
    ui_state: dict = field(default_factory=dict)  # 界面状态（窗口位置/分栏等），按窗口名分键存放

    @classmethod
    def load(cls) -> "AppConfig":
        path = config_dir() / "config.json"
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("配置文件顶层不是对象")
                known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
                cfg = cls(**known)
                # 字段类型不对（手改坏了）时，逐项回退为默认值，免得后面使用时报错
                defaults = cls()
                for name in cls.__dataclass_fields__:
                    if not isinstance(getattr(cfg, name), type(getattr(defaults, name))):
                        setattr(cfg, name, getattr(defaults, name))
                return cfg
            except (OSError, ValueError, TypeError):
                pass  # 配置损坏时回退默认值，不阻止启动
        return cls()

    def save(self) -> None:
        """先写临时文件再替换，写到一半崩溃也不会损坏原配置。"""
        d = config_dir()
        d.mkdir(parents=True, exist_ok=True)
        target = d / "config.json"
        with tempfile.NamedTemporaryFile(dir=d, prefix="config-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
        try:
            tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
            with _SAVE_LOCK:
                tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
