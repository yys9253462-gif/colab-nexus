# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）全能远程节点工作台核心服务。

核心能力：
1. 代码与运维命令执行（simulation 模式下提供受控隔离沙箱与节点遥测回显，
   live 模式下通过 Jupyter/代理端点或安全外壳通道转发执行），全部落库执行历史；
2. 远程文件管理器（目录列表、文本读取/下载、在线编辑保存、上传、新建目录、删除），
   内置严格路径穿越防护（拒绝 ..、绝对路径、盘符越权、空字节与符号链接逃逸）；
3. 交互式网页终端会话引擎（支持常用运维指令、清屏控制符、节点遥测查询与断连资源清理）；
4. 一键生成标准 ~/.ssh/config 与远程编辑器连接片段（永不泄露私钥或密码明文）。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import time
import types
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

import httpx
from fastapi import HTTPException, status

from app.config import get_settings
from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import WorkbenchExecOut, WorkbenchExecRequest
from app.security import utc_now_iso


# 单次文件读写与上传上限（10 MB）
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
# 允许仿真 Python 沙箱导入的安全标准库白名单
SAFE_PYTHON_MODULES = frozenset(
    {
        "math",
        "json",
        "datetime",
        "statistics",
        "random",
        "re",
        "collections",
        "itertools",
        "functools",
        "time",
        "platform",
        "hashlib",
        "base64",
        "decimal",
    }
)
# 仿真 Python 沙箱允许的安全内建函数
SAFE_BUILTINS: Dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "format": format,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "pow": pow,
    "print": print,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "type": type,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "ZeroDivisionError": ZeroDivisionError,
}

# 活跃终端连接跟踪（便于监控与断连清理）
ACTIVE_TERMINAL_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _get_node_or_404(node_id: str) -> Dict[str, Any]:
    """查询目标算力节点，不存在则抛出可读中文 404。"""
    clean_id = (node_id or "").strip()
    if not clean_id or not re.fullmatch(r"[A-Za-z0-9._-]+", clean_id) or ".." in clean_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="节点标识格式不合法")
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT id, name, source_type, account_id, gpu_type, vram_total_gb, vram_used_gb,
                   disk_total_gb, disk_used_gb, gpu_util_percent, cu_per_hour, status,
                   lock_holder, endpoint_url, ssh_host, ssh_port, ssh_user, mode
            FROM pool_nodes WHERE id = ?
            """,
            (clean_id,),
        ).fetchone()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"未找到指定算力节点：{clean_id}",
        )
    return dict(row)


def _ensure_node_sandbox(node: Dict[str, Any]) -> Path:
    """确保指定节点的本地隔离沙箱工作区目录存在，并在首次访问时写入示范文件。"""
    settings = get_settings()
    root = (settings.sandbox_dir / node["id"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    readme_file = root / "README.md"
    if not readme_file.exists():
        readme_content = (
            f"# 星穹算力台节点工作区（{node['name']}）\n\n"
            f"- 节点编号：`{node['id']}`\n"
            f"- 显卡规格：`{node['gpu_type']}`（{node['vram_total_gb']} GB 显存）\n"
            f"- 说明：本目录为受控隔离工作区，支持代码运行、文件在线编辑与终端调试。\n"
        )
        with open(readme_file, "wb") as handle:
            handle.write(readme_content.encode("utf-8"))

        demo_py = root / "train_demo.py"
        py_content = (
            "# -*- coding: utf-8 -*-\n"
            "import torch\n"
            "print('当前可用显卡：', torch.cuda.get_device_name(0))\n"
            "print('CUDA 就绪状态：', torch.cuda.is_available())\n"
        )
        with open(demo_py, "wb") as handle:
            handle.write(py_content.encode("utf-8"))

        cfg_file = root / "config.json"
        cfg_content = json.dumps(
            {
                "node_id": node["id"],
                "gpu_type": node["gpu_type"],
                "precision": "bf16",
                "batch_size": 4,
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n"
        with open(cfg_file, "wb") as handle:
            handle.write(cfg_content.encode("utf-8"))

        (root / "outputs").mkdir(exist_ok=True)
    return root


def resolve_safe_path(
    node_id: str,
    rel_path: str = "",
    *,
    allow_root: bool = False,
) -> Tuple[Dict[str, Any], Path, Path, str]:
    """严格校验并解析节点沙箱内相对路径，拦截一切路径穿越与越权访问。

    返回：(节点字典, 沙箱根目录绝对路径, 目标绝对路径, 规范化相对路径)
    """
    node = _get_node_or_404(node_id)
    root = _ensure_node_sandbox(node)

    raw = rel_path or ""
    # 检查原始串及 URL 解码后的隐藏穿越字符
    decoded = unquote(raw)
    for candidate_str in (raw, decoded):
        if "\x00" in candidate_str:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="拒绝非法路径访问：路径包含非法空字节",
            )
        stripped = candidate_str.strip()
        if not stripped:
            continue
        if stripped.startswith(("/", "\\", "~")):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="拒绝越权路径访问：禁止使用绝对路径或主目录前缀",
            )
        # 拦截 Windows 盘符（如 C:\...）或 NTFS 备用数据流（含冒号）
        if ":" in stripped:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="拒绝越权路径访问：路径禁止包含驱动器盘符或冒号",
            )
        normalized_slashes = stripped.replace("\\", "/")
        segments = [seg for seg in normalized_slashes.split("/") if seg != ""]
        for seg in segments:
            if seg == "..":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="拒绝非法路径访问：检测到上级目录穿越（..）",
                )

    clean_rel = raw.strip().replace("\\", "/").strip("/")
    if not clean_rel or clean_rel == ".":
        if not allow_root:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请指定有效的文件或子目录路径，不允许直接操作工作区根目录",
            )
        return node, root, root, ""

    # 逐级构造路径并防御符号链接逃逸
    current = root
    clean_parts: List[str] = []
    for part in clean_rel.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="拒绝非法路径访问：检测到上级目录穿越（..）",
            )
        current = current / part
        if current.is_symlink():
            resolved_link = current.resolve()
            try:
                resolved_link.relative_to(root)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="拒绝越权路径访问：检测到符号链接指向工作区外部",
                ) from exc
        clean_parts.append(part)

    target = current.resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="拒绝越权路径访问：目标路径超出节点隔离工作区边界",
        ) from exc

    normalized_rel = "/".join(clean_parts)
    return node, root, target, normalized_rel


# ======================== 远程文件管理器 ========================
def list_files(node_id: str, path: str = "") -> Dict[str, Any]:
    """列出节点工作区指定目录下的文件和子目录。"""
    _node, _root, target, rel = resolve_safe_path(node_id, path, allow_root=True)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"目标目录不存在：{rel or '/'}")
    if not target.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="指定路径不是目录")

    entries: List[Dict[str, Any]] = []
    for child in target.iterdir():
        # 跳过任何指向沙箱外的异常符号链接
        if child.is_symlink():
            try:
                child.resolve().relative_to(_root)
            except ValueError:
                continue
        stat_info = child.stat()
        child_rel = f"{rel}/{child.name}" if rel else child.name
        updated_iso = datetime.fromtimestamp(stat_info.st_mtime, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        entries.append(
            {
                "name": child.name,
                "path": child_rel,
                "is_dir": child.is_dir(),
                "size": 0 if child.is_dir() else int(stat_info.st_size),
                "updated_at": updated_iso,
            }
        )
    entries.sort(key=lambda item: (0 if item["is_dir"] else 1, item["name"].lower()))
    return {"node_id": node_id, "path": rel, "items": entries}


def read_file_content(node_id: str, path: str) -> Tuple[Path, str, bytes]:
    """读取远端文件原始字节，用于在线查看或文件下载。"""
    _node, _root, target, rel = resolve_safe_path(node_id, path, allow_root=False)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"文件不存在：{rel}")
    if target.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能直接读取目录内容")
    data = target.read_bytes()
    return target, rel, data


def write_file_content(node_id: str, path: str, content: str, actor: str = "admin") -> Dict[str, Any]:
    """在线创建或更新远端文本文件（UTF-8 二进制落盘，防路径穿越）。"""
    _node, _root, target, rel = resolve_safe_path(node_id, path, allow_root=False)
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="写入内容超过单文件大小上限（10 MB）",
        )
    if target.exists() and target.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标路径为目录，无法覆盖为文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(encoded)
    write_audit_log(
        action="workbench.file_write",
        resource=f"node:{node_id}/{rel}",
        detail=f"在节点 {node_id} 保存文本文件 {rel}（{len(encoded)} 字节）",
        actor=actor,
    )
    return {"ok": True, "path": rel, "size": len(encoded)}


def upload_file_bytes(
    node_id: str,
    filename: str,
    data: bytes,
    dir_path: str = "",
    actor: str = "admin",
) -> Dict[str, Any]:
    """安全接收上传文件并写入节点工作区。"""
    raw_name = (filename or "").strip()
    if (
        not raw_name
        or "\x00" in raw_name
        or "/" in raw_name
        or "\\" in raw_name
        or ":" in raw_name
        or raw_name in {".", ".."}
        or ".." in raw_name
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="上传文件名不合法，禁止包含路径分隔符、盘符或上级目录穿越符号",
        )
    if len(data) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="上传文件体积超过单文件上限（10 MB）",
        )
    rel_target = f"{dir_path.strip().strip('/')}/{raw_name}" if dir_path and dir_path.strip() else raw_name
    _node, _root, target, rel = resolve_safe_path(node_id, rel_target, allow_root=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(data)
    write_audit_log(
        action="workbench.file_upload",
        resource=f"node:{node_id}/{rel}",
        detail=f"向节点 {node_id} 上传文件 {rel}（{len(data)} 字节）",
        actor=actor,
    )
    return {"ok": True, "path": rel, "size": len(data)}


def create_directory(node_id: str, path: str, actor: str = "admin") -> Dict[str, Any]:
    """在节点工作区内安全创建新目录。"""
    _node, _root, target, rel = resolve_safe_path(node_id, path, allow_root=False)
    if target.exists() and not target.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="同名文件已存在，无法创建目录")
    target.mkdir(parents=True, exist_ok=True)
    write_audit_log(
        action="workbench.file_mkdir",
        resource=f"node:{node_id}/{rel}",
        detail=f"在节点 {node_id} 创建目录 {rel}",
        actor=actor,
    )
    return {"ok": True, "path": rel}


def delete_file_or_dir(node_id: str, path: str, actor: str = "admin") -> Dict[str, Any]:
    """安全删除节点工作区中的指定文件或子目录。"""
    _node, root, target, rel = resolve_safe_path(node_id, path, allow_root=False)
    if target == root:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="禁止删除工作区根目录")
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"要删除的目标不存在：{rel}")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    write_audit_log(
        action="workbench.file_delete",
        resource=f"node:{node_id}/{rel}",
        detail=f"在节点 {node_id} 删除路径 {rel}",
        actor=actor,
    )
    return {"ok": True, "deleted_path": rel}


# ======================== 代码与运维命令执行 ========================
def _build_mock_torch_module(node: Dict[str, Any]) -> types.ModuleType:
    """为仿真 Python 沙箱构造模拟显卡遥测的 torch 虚拟模块。"""
    torch_mod = types.ModuleType("torch")
    cuda_mod = types.ModuleType("torch.cuda")
    total_bytes = int(float(node["vram_total_gb"]) * (1024**3))
    used_bytes = int(float(node["vram_used_gb"]) * (1024**3))
    free_bytes = max(0, total_bytes - used_bytes)

    cuda_mod.is_available = lambda: True  # type: ignore[attr-defined]
    cuda_mod.device_count = lambda: 1  # type: ignore[attr-defined]
    cuda_mod.get_device_name = lambda idx=0: f"NVIDIA {node['gpu_type']} (仿真节点 {node['id']})"  # type: ignore[attr-defined]
    cuda_mod.mem_get_info = lambda idx=0: (free_bytes, total_bytes)  # type: ignore[attr-defined]
    torch_mod.__version__ = "2.5.1+cu124-sim"  # type: ignore[attr-defined]
    torch_mod.cuda = cuda_mod  # type: ignore[attr-defined]
    return torch_mod


def _build_sandbox_os_module(root: Path) -> types.ModuleType:
    """为仿真 Python 沙箱构造仅限当前节点目录的只读 os 虚拟模块。"""
    os_mod = types.ModuleType("os")
    os_mod.getcwd = lambda: "/workspace"  # type: ignore[attr-defined]

    def _safe_listdir(path: str = ".") -> List[str]:
        if path in {"", ".", "/workspace"}:
            return sorted(p.name for p in root.iterdir())
        raise PermissionError("仿真沙箱仅允许列出工作区根目录")

    os_mod.listdir = _safe_listdir  # type: ignore[attr-defined]
    return os_mod


def _exec_python_sandbox(node: Dict[str, Any], root: Path, code: str) -> Tuple[int, str, str]:
    """在严格受控的内存沙箱中执行 Python 演示代码并捕获标准输出与错误输出。"""
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    mock_torch = _build_mock_torch_module(node)
    mock_os = _build_sandbox_os_module(root)

    def _safe_import(name: str, globals_dict: Any = None, locals_dict: Any = None, fromlist: Any = (), level: int = 0) -> Any:
        top_pkg = name.split(".", 1)[0]
        if top_pkg == "torch":
            return mock_torch
        if top_pkg == "os":
            return mock_os
        if top_pkg in SAFE_PYTHON_MODULES:
            return __import__(name, globals_dict, locals_dict, fromlist, level)
        raise ImportError(f"仿真沙箱安全策略禁止导入模块：{name}（切换至 live 模式后将在远端节点执行）")

    builtins_copy = dict(SAFE_BUILTINS)
    builtins_copy["__import__"] = _safe_import
    sandbox_globals: Dict[str, Any] = {
        "__builtins__": builtins_copy,
        "__name__": "__main__",
        "NEXUS_NODE_ID": node["id"],
        "NEXUS_GPU_TYPE": node["gpu_type"],
        "NEXUS_MODE": "simulation",
    }

    try:
        compiled = compile(code, "<workbench_sandbox>", "exec")
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            exec(compiled, sandbox_globals, sandbox_globals)  # noqa: S102
        out_text = stdout_buf.getvalue()
        if not out_text and not stderr_buf.getvalue():
            out_text = f"[仿真执行完成] 节点 {node['name']}（{node['gpu_type']}）已执行 Python 代码块，无标准输出。\n"
        return 0, out_text, stderr_buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        return 1, stdout_buf.getvalue(), f"{type(exc).__name__}: {exc}\n"


def _render_nvidia_smi(node: Dict[str, Any]) -> str:
    """根据数据库节点实时显存与负载渲染仿真 nvidia-smi 表格。"""
    vram_used_mb = int(float(node["vram_used_gb"]) * 1024)
    vram_total_mb = int(float(node["vram_total_gb"]) * 1024)
    util = int(float(node["gpu_util_percent"]))
    return (
        "+-----------------------------------------------------------------------------+\n"
        "| NVIDIA-SMI 550.90.07    Driver Version: 550.90.07    CUDA Version: 12.4     |\n"
        "|-------------------------------+----------------------+----------------------+\n"
        f"| 0  NVIDIA {node['gpu_type']:<18}  | {vram_used_mb:>6}MiB / {vram_total_mb:>6}MiB |      {util:>3}%   Default |\n"
        "+-------------------------------+----------------------+----------------------+\n"
        f"[节点: {node['name']} | 状态: {node['status']} | 锁: {node.get('lock_holder') or '空闲'}]\n"
    )


def exec_bash_sandbox(node: Dict[str, Any], root: Path, command: str) -> Tuple[int, str, str]:
    """在仿真模式下安全模拟常见 Linux/显卡运维命令，涉及文件读取强制走路径穿越检查。"""
    raw = (command or "").strip()
    if not raw:
        return 0, "", ""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    outputs: List[str] = []
    errors: List[str] = []
    exit_code = 0

    for line in lines:
        try:
            tokens = shlex.split(line)
        except ValueError:
            tokens = line.split()
        if not tokens:
            continue
        cmd = tokens[0]
        args = tokens[1:]

        if cmd == "nvidia-smi":
            outputs.append(_render_nvidia_smi(node))
        elif cmd == "pwd":
            outputs.append("/workspace\n")
        elif cmd == "whoami":
            outputs.append(f"{node.get('ssh_user') or 'nexus'}\n")
        elif cmd == "uname":
            outputs.append(f"Linux {node['id']} 6.1.85+ #1 SMP PREEMPT_DYNAMIC x86_64 GNU/Linux (simulation)\n")
        elif cmd == "date":
            outputs.append(f"{utc_now_iso()}\n")
        elif cmd == "uptime":
            outputs.append(" 10:42:00 up 2:18,  1 user,  load average: 0.42, 0.38, 0.31\n")
        elif cmd == "df":
            used = float(node["disk_used_gb"])
            total = float(node["disk_total_gb"])
            avail = max(0.0, total - used)
            pct = int((used / total) * 100) if total > 0 else 0
            outputs.append(
                "文件系统          容量   已用   可用 已用% 挂载点\n"
                f"/dev/nvme0n1p1  {total:>5.1f}G {used:>5.1f}G {avail:>5.1f}G  {pct:>3}% /workspace\n"
            )
        elif cmd == "free":
            outputs.append(
                "              总内存        已用        空闲      可用内存\n"
                "Mem:          51.0Gi      11.4Gi      31.2Gi      39.6Gi\n"
            )
        elif cmd == "ps":
            outputs.append(
                "USER       PID %CPU %MEM COMMAND\n"
                "nexus        1  0.2  0.4 /usr/bin/python3 -m jupyterlab\n"
                f"nexus       42 18.5  9.2 /usr/bin/python3 -m nexus_worker --gpu {node['gpu_type']}\n"
            )
        elif cmd == "ls":
            rel_arg = next((a for a in args if not a.startswith("-")), "")
            try:
                listing = list_files(node["id"], rel_arg)
                rows = []
                for it in listing["items"]:
                    mark = "/" if it["is_dir"] else ""
                    rows.append(f"{'d' if it['is_dir'] else '-'}rw-r--r-- {it['size']:>8} {it['updated_at']} {it['name']}{mark}")
                outputs.append(("\n".join(rows) + "\n") if rows else "(空目录)\n")
            except HTTPException as exc:
                exit_code = 1
                errors.append(f"{exc.detail}\n")
        elif cmd == "cat":
            if not args:
                exit_code = 1
                errors.append("用法错误：cat 需要指定相对文件路径\n")
            else:
                try:
                    _t, _r, data = read_file_content(node["id"], args[0])
                    outputs.append(data.decode("utf-8", errors="replace"))
                    if not outputs[-1].endswith("\n"):
                        outputs[-1] += "\n"
                except HTTPException as exc:
                    exit_code = 1
                    errors.append(f"{exc.detail}\n")
        elif cmd == "echo":
            outputs.append(" ".join(args) + "\n")
        elif cmd in {"python", "python3"} and args and args[0] == "--version":
            outputs.append("Python 3.11.10 (colab-nexus simulation)\n")
        elif cmd == "env":
            outputs.append(
                f"NEXUS_MODE=simulation\nNEXUS_NODE_ID={node['id']}\n"
                f"NEXUS_GPU={node['gpu_type']}\nWORKSPACE=/workspace\n"
            )
        elif cmd == "status":
            outputs.append(
                f"节点：{node['name']} ({node['id']})\n"
                f"状态：{node['status']} | 显卡：{node['gpu_type']} ({node['vram_used_gb']}/{node['vram_total_gb']} GB)\n"
                f"磁盘：{node['disk_used_gb']}/{node['disk_total_gb']} GB | 独占锁：{node.get('lock_holder') or '无'}\n"
            )
        elif cmd == "help":
            outputs.append(
                "星穹工作台内置运维指令：nvidia-smi, status, ls, pwd, cat <文件>, df -h, free -h, ps, whoami, uname -a, date, env, echo, clear, exit\n"
            )
        else:
            outputs.append(
                f"[仿真终端回显] 已在隔离沙箱模拟执行 `{line}`（当前为 simulation 模式，不会对宿主机产生副作用）。\n"
            )

    return exit_code, "".join(outputs), "".join(errors)


async def execute_code(
    node_id: str,
    req: WorkbenchExecRequest,
    actor: str = "admin",
) -> WorkbenchExecOut:
    """在指定节点执行 Python 或 Bash 代码并持久化执行历史。"""
    node = _get_node_or_404(node_id)
    if node["status"] == "stopped":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"节点「{node['name']}」当前处于已停机状态，请先启动节点后再执行代码",
        )
    mode = get_runtime_mode()
    root = _ensure_node_sandbox(node)
    start = time.monotonic()

    if mode == "simulation":
        if req.language == "python":
            loop = asyncio.get_running_loop()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                fut = loop.run_in_executor(pool, _exec_python_sandbox, node, root, req.code)
                try:
                    exit_code, stdout_text, stderr_text = await asyncio.wait_for(
                        fut, timeout=float(req.timeout_seconds)
                    )
                except asyncio.TimeoutError:
                    exit_code, stdout_text, stderr_text = (
                        124,
                        "",
                        f"仿真沙箱执行超时（超过 {req.timeout_seconds} 秒限制）\n",
                    )
        else:
            exit_code, stdout_text, stderr_text = exec_bash_sandbox(node, root, req.code)
    else:
        # live 模式：向节点代理执行端点投递请求
        endpoint = (node.get("endpoint_url") or "").rstrip("/")
        if not endpoint:
            exit_code, stdout_text, stderr_text = (
                1,
                "",
                f"真实云端模式执行失败：节点 {node['id']} 未配置远端执行代理端点地址\n",
            )
        else:
            try:
                async with httpx.AsyncClient(timeout=float(req.timeout_seconds)) as client:
                    resp = await client.post(
                        f"{endpoint}/exec",
                        json={"language": req.language, "code": req.code, "timeout": req.timeout_seconds},
                    )
                if resp.status_code < 400:
                    data = resp.json()
                    exit_code = int(data.get("exit_code", 0))
                    stdout_text = str(data.get("stdout", ""))
                    stderr_text = str(data.get("stderr", ""))
                else:
                    exit_code = 1
                    stdout_text = ""
                    stderr_text = f"远端节点返回状态码 {resp.status_code}：{resp.text[:200]}\n"
            except Exception as exc:  # noqa: BLE001
                exit_code = 1
                stdout_text = ""
                stderr_text = f"连接远端节点执行通道失败：{exc}\n"

    duration_ms = max(1, int((time.monotonic() - start) * 1000))
    exec_id = f"exec-{uuid.uuid4().hex[:12]}"
    now_iso = utc_now_iso()

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO workbench_executions (
                id, node_id, language, code, exit_code, stdout, stderr, duration_ms, mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                exec_id,
                node["id"],
                req.language,
                req.code,
                exit_code,
                stdout_text,
                stderr_text,
                duration_ms,
                mode,
                now_iso,
            ),
        )

    write_audit_log(
        action="workbench.exec",
        resource=f"node:{node['id']}",
        detail=f"在节点「{node['name']}」执行 {req.language} 代码（退出码 {exit_code}，耗时 {duration_ms}ms）",
        actor=actor,
        status="ok" if exit_code == 0 else "failed",
    )

    return WorkbenchExecOut(
        id=exec_id,
        node_id=node["id"],
        language=req.language,
        code=req.code,
        exit_code=exit_code,
        stdout=stdout_text,
        stderr=stderr_text,
        duration_ms=duration_ms,
        mode=mode,
        created_at=now_iso,
    )


def get_exec_history(node_id: str, limit: int = 30) -> Dict[str, Any]:
    """分页倒序获取节点的代码执行历史。"""
    _get_node_or_404(node_id)
    safe_limit = max(1, min(limit, 200))
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT id, node_id, language, code, exit_code, stdout, stderr, duration_ms, mode, created_at
            FROM workbench_executions
            WHERE node_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (node_id, safe_limit),
        ).fetchall()
        total_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM workbench_executions WHERE node_id = ?",
            (node_id,),
        ).fetchone()
    items = [WorkbenchExecOut(**dict(r)) for r in rows]
    return {"items": items, "total": int(total_row["cnt"]) if total_row else len(items)}


# ======================== 安全外壳配置导出 ========================
def generate_ssh_config(node_id: str) -> Dict[str, Any]:
    """为指定节点生成标准 ~/.ssh/config 与远程编辑器直连片段（绝不回传明文私钥/口令）。"""
    node = _get_node_or_404(node_id)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", node["id"]).strip("-").lower() or "nexus-node"
    host_alias = f"colab-nexus-{slug}"
    ssh_user = node.get("ssh_user") or "nexus"
    ssh_port = int(node.get("ssh_port") or 22)

    if node["source_type"] == "ssh" and node.get("ssh_host"):
        host_name = str(node["ssh_host"])
        comment = f"# 星穹算力台自有安全外壳显卡节点：{node['name']}（{node['gpu_type']}）"
        extra_lines = f"  IdentityFile ~/.ssh/{host_alias}_id_ed25519"
    else:
        host_name = f"{slug}.tunnel.colab-nexus.invalid"
        comment = f"# 星穹算力台协作笔记本隧道节点：{node['name']}（{node['gpu_type']}）"
        extra_lines = (
            f"  IdentityFile ~/.ssh/{host_alias}_id_ed25519\n"
            "  # 真实云端模式下可替换为云端代理或反向隧道主机地址"
        )

    ssh_config_text = (
        f"{comment}\n"
        f"Host {host_alias}\n"
        f"  HostName {host_name}\n"
        f"  Port {ssh_port}\n"
        f"  User {ssh_user}\n"
        f"{extra_lines}\n"
        "  ServerAliveInterval 30\n"
        "  ServerAliveCountMax 3\n"
        "  StrictHostKeyChecking accept-new\n"
    )
    return {
        "node_id": node["id"],
        "host_alias": host_alias,
        "ssh_config": ssh_config_text,
        "connect_command": f"ssh {host_alias}",
        "vscode_remote_uri": f"vscode://vscode-remote/ssh-remote+{host_alias}/workspace",
    }
