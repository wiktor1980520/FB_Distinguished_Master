"""共享运行环境入口。

由小型启动器 wangpai-publish.exe / wangpai-pull.exe 调用：
根据环境变量 WANGPAI_APP_DIR 找到程序目录，加载最新版程序脚本
（.state/app/<role>/wangpai_client.py），程序数据目录仍保持在程序目录下。
"""
import os
import runpy
import sys
from pathlib import Path


def _show_error(text: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, "海外短剧分发", 0x10)
    except Exception:
        pass


def main() -> None:
    role = os.environ.get("WANGPAI_ROLE", "").strip().lower()
    if role not in ("publish", "pull"):
        exe_name = Path(sys.executable).name.lower()
        role = "pull" if "pull" in exe_name else "publish"
    raw_dir = os.environ.get("WANGPAI_APP_DIR", "").strip()
    app_dir = Path(raw_dir).expanduser().resolve() if raw_dir else Path.cwd().resolve()

    script_env = os.environ.get("WANGPAI_APP_SCRIPT", "").strip()
    candidates = []
    if script_env:
        candidates.append(Path(script_env))
    candidates.append(app_dir / ".state" / "app" / role / "wangpai_client.py")
    candidates.append(app_dir / "wangpai_client.py")
    script = next((p for p in candidates if p.is_file()), None)
    if script is None:
        _show_error(
            f"未找到 {role} 程序文件，请检查程序目录：\n{app_dir}\n\n"
            "如仍无法启动，请重新下载启动器或重新运行运行环境安装程序。"
        )
        raise SystemExit(2)

    os.environ["WANGPAI_ROLE"] = role
    os.environ["WANGPAI_APP_DIR"] = str(app_dir)
    sys.argv = [str(script), *sys.argv[1:]]
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
