r"""从一张 PNG 生成 Windows 多尺寸应用图标。

用法（仓库根目录，需已安装 ui 依赖）：

    .venv\\Scripts\\python.exe packaging\\build_app_icon.py
    .venv\\Scripts\\python.exe packaging\\build_app_icon.py 源图.png 目标.ico

只依赖 PySide6：每档尺寸用 QImage 平滑缩放后编码为 32 位 BMP 帧，
任务栏、资源管理器与 PyInstaller 都能直接读取，无需额外安装 Pillow。
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path
from typing import Any

SIZES = (16, 24, 32, 48, 64, 128, 256)
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "src" / "astra_trade" / "apps" / "desktop" / "assets"
DEFAULT_SOURCE = ASSETS / "app_icon.png"


def _dib_frame(image: Any) -> bytes:
    """把 QImage 编码为 ICO 帧使用的 32 位 BMP 数据（含 AND 掩码）。"""
    from PySide6.QtGui import QImage

    size = image.width()
    if image.width() != image.height():
        raise SystemExit("图标必须是正方形")
    img = image.convertToFormat(QImage.Format.Format_ARGB32)
    rows: list[bytes] = []
    # BMP 像素按行从下往上存储，且通道顺序为 BGRA。
    for y in range(size - 1, -1, -1):
        row = bytearray()
        for x in range(size):
            color = img.pixelColor(x, y)
            row += bytes((color.blue(), color.green(), color.red(), color.alpha()))
        rows.append(bytes(row))
    pixels = b"".join(rows)
    # AND 掩码按 1 位/像素、每行 4 字节对齐；32 位图靠 alpha 通道透明，掩码全 0。
    mask_stride = ((size + 31) // 32) * 4
    mask = b"\x00" * (mask_stride * size)
    header = struct.pack(
        "<IiiHHIIiiII",
        40,  # biSize
        size,  # biWidth
        size * 2,  # biHeight：颜色数据 + AND 掩码
        1,  # biPlanes
        32,  # biBitCount
        0,  # biCompression = BI_RGB
        len(pixels) + len(mask),  # biSizeImage
        0,
        0,
        0,
        0,
    )
    return header + pixels + mask


def build_icon(source: Path, target: Path) -> list[int]:
    """读取 PNG 并写出多尺寸 ICO，返回实际写入的尺寸列表。"""
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImage

    image = QImage(str(source))
    if image.isNull():
        raise SystemExit(f"无法读取图标: {source}")

    frames: list[bytes] = []
    for size in SIZES:
        scaled = image.scaled(
            QSize(size, size),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        frames.append(_dib_frame(scaled))

    entry = struct.Struct("<BBBBHHII")
    offset = 6 + entry.size * len(frames)
    directory = bytearray(struct.pack("<HHH", 0, 1, len(frames)))
    for size, data in zip(SIZES, frames, strict=True):
        # 256 在 ICO 头里写 0，表示“大于等于 256”。
        dim = 0 if size >= 256 else size
        directory += entry.pack(dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(bytes(directory) + b"".join(frames))
    return list(SIZES)


def main(argv: list[str]) -> int:
    """命令行入口：默认把 assets/app_icon.png 转成同目录 app_icon.ico。"""
    source = Path(argv[0]) if argv else DEFAULT_SOURCE
    target = Path(argv[1]) if len(argv) > 1 else source.with_suffix(".ico")
    sizes = build_icon(source, target)
    joined = ", ".join(f"{size}x{size}" for size in sizes)
    print(f"已生成 {target}（{joined}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
