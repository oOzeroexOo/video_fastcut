from __future__ import annotations

import csv
import json
import queue
import re
import shlex
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import tkinter as tk
from tkinter import filedialog, messagebox, ttk


APP_TITLE = "视频批量延展与本地化工具"
CONFIG_FILE = Path(__file__).with_name("video_localization_config.json")
DEFAULT_FFMPEG = "ffmpeg"
DEFAULT_FFPROBE = "ffprobe"
DEFAULT_WUDIHUA_DIR = r"F:/视频工程/20260414三角洲商业化/06-图片素材/本地化图片素材/wudihua"
DEFAULT_FRAME_DIR = r"F:/视频工程/20260414三角洲商业化/03-视频素材/视频右上角贴片"
DEFAULT_POV_DIR = r"F:/视频工程/20260414三角洲商业化/06-图片素材/本地化图片素材/POV"
DEFAULT_ENDING_DIR = r"F:/视频工程/20260414三角洲商业化/03-视频素材/落版"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".m4v"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALL_ASSET_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS

WUDIHUA_RULE = "10:H-h-10"
FRAME_RULE = "0:0"
DEFAULT_POV_ALIGN = "居中"
DEFAULT_POV_MARGIN_X = "0"
DEFAULT_POV_MARGIN_Y = "100"
DEFAULT_POV_START = "0"
DEFAULT_POV_END = "3"
ENDING_RULE = "接在视频最后"

BG_COLOR = "#09111f"
PANEL_COLOR = "#121d30"
PANEL_ALT = "#18253d"
TEXT_COLOR = "#eef4ff"
MUTED_TEXT = "#8ca0c3"
ACCENT = "#48d5ff"
ACCENT_2 = "#7df0bf"
ENTRY_BG = "#0e1727"


@dataclass
class OverlayAsset:
    label: str
    path: Path
    expression: str
    full_frame: bool = False


@dataclass
class RuleRow:
    row_number: int
    source_key: str
    wudihua_key: str
    frame_key: str
    pov_key: str
    ending_key: str
    output_name: str = ""
    output_dir_rule: str = ""

    @property
    def locale_tag(self) -> str:
        return extract_locale_tag(self.ending_key, self.frame_key, self.wudihua_key, self.pov_key)


@dataclass
class VideoTask:
    row_number: int
    source_video: Path
    overlays: list[OverlayAsset]
    ending_video: Path | None
    ending_rule: str
    output_dir: Path
    output_name: str
    locale_tag: str
    variant_code: str
    rule_summary: str


def normalize_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip().strip('"').strip("'")


def slugify_name(value: str) -> str:
    text = normalize_text(value).lower()
    return re.sub(r"[\s\-_]+", "", text)


def base_video_key(value: str) -> str:
    text = normalize_text(value)
    stem = Path(text).stem
    stem = re.sub(r"\s+", "", stem)
    tokens = [token for token in re.split(r"[-_]+", stem) if token]
    filtered_tokens = []
    removed_variant = False
    for token in tokens:
        if not removed_variant and token.lower() in {"h", "s", "f"}:
            removed_variant = True
            continue
        filtered_tokens.append(token)
    if filtered_tokens:
        return slugify_name("_".join(filtered_tokens))

    collapsed = re.sub(r"[-_](h|s|f)(?=$|[-_])", "", stem, count=1, flags=re.IGNORECASE)
    return slugify_name(collapsed)


def detect_variant_code(value: str) -> str:
    text = normalize_text(value)
    stem = Path(text).stem
    tokens = [token for token in re.split(r"[-_]+", stem) if token]
    for token in tokens:
        if token.lower() in {"h", "s", "f"}:
            return token.upper()

    match = re.search(r"([hsf])$", text, flags=re.IGNORECASE)
    if match:
        return match.group(1).upper()
    match = re.search(r"([hsf])$", stem, flags=re.IGNORECASE)
    if match:
        return match.group(1).upper()
    upper = stem.upper()
    if "1920X1080" in upper or "1920_1080" in upper:
        return "H"
    if "1080X1920" in upper or "1080_1920" in upper:
        return "S"
    if "1080X1080" in upper or "1080_1080" in upper:
        return "F"
    raise ValueError(f"无法识别尺寸标记 H/S/F（示例支持：3D打印_H、3D打印_F_B）: {value}")


def extract_locale_tag(*values: str) -> str:
    for value in values:
        text = normalize_text(value)
        matches = re.findall(r"([A-Za-z]{2,5})(?=(?:[-_](?:[HSF]))?$|$)", text)
        if matches:
            return matches[-1].upper()
    return "LOC"


def build_output_name(source_video: Path, locale_tag: str) -> str:
    return f"{source_video.stem}_{locale_tag}_localized.mp4"


def resolve_output_name(custom_name: str, source_video: Path, locale_tag: str) -> str:
    text = normalize_text(custom_name)
    if not text:
        return build_output_name(source_video, locale_tag)

    suffix = Path(text).suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return text
    return f"{text}.mp4"


def resolve_output_dir(
    base_output_dir: Path,
    custom_rule: str,
    source_video: Path,
    locale_tag: str,
    variant_code: str,
    output_name: str,
) -> Path:
    rule_text = normalize_text(custom_rule)
    if not rule_text:
        return base_output_dir / variant_code / locale_tag

    output_stem = Path(output_name).stem
    formatted = rule_text.format(
        variant=variant_code,
        locale=locale_tag,
        source=source_video.stem,
        output=output_stem,
    )
    relative_path = Path(formatted.replace("\\", "/"))
    if relative_path.is_absolute():
        return relative_path
    return base_output_dir / relative_path


def build_pov_rule(
    align: str,
    margin_x: str,
    margin_y: str,
    start_time: str,
    end_time: str,
) -> str:
    align_text = normalize_text(align) or DEFAULT_POV_ALIGN
    margin_x_value = normalize_text(margin_x) or DEFAULT_POV_MARGIN_X
    margin_y_value = normalize_text(margin_y) or DEFAULT_POV_MARGIN_Y
    start_value = normalize_text(start_time) or DEFAULT_POV_START
    end_value = normalize_text(end_time) or DEFAULT_POV_END

    if align_text == "左对齐":
        x_expr = margin_x_value
    elif align_text == "右对齐":
        x_expr = f"W-w-{margin_x_value}"
    else:
        x_expr = f"(W-w)/2+{margin_x_value}"

    return f"{x_expr}:{margin_y_value}:enable='between(t,{start_value},{end_value})'"


def read_text_with_fallback(path: Path) -> str:
    encodings = ["utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16"]
    last_error: Exception | None = None
    for encoding in encodings:
        try:
            return path.read_text(encoding=encoding)
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"无法读取规则文件: {path}\n{last_error}")


def read_csv_rows(path: Path) -> list[list[str]]:
    text = read_text_with_fallback(path)
    rows: list[list[str]] = []
    for row in csv.reader(text.splitlines()):
        rows.append([normalize_text(part) for part in row])
    return rows


def parse_rule_file(rule_path: Path) -> list[RuleRow]:
    if rule_path.suffix.lower() == ".csv":
        raw_rows = read_csv_rows(rule_path)
    else:
        text = read_text_with_fallback(rule_path)
        raw_rows = [[normalize_text(part) for part in line.split("\t")] for line in text.splitlines()]

    rows_data = [row for row in raw_rows if any(cell.strip() for cell in row)]
    if not rows_data:
        raise RuntimeError("规则文件为空。")

    rows: list[RuleRow] = []
    data_index = 0
    for parts in rows_data:
        if len(parts) < 5:
            continue
        if "视频" in parts[0] and "无敌话" in parts[1]:
            continue
        data_index += 1
        rows.append(
            RuleRow(
                row_number=data_index,
                source_key=parts[0],
                wudihua_key=parts[1],
                frame_key=parts[2],
                pov_key=parts[3],
                ending_key=parts[4],
                output_name=parts[5] if len(parts) > 5 else "",
                output_dir_rule=parts[6] if len(parts) > 6 else "",
            )
        )

    if not rows:
        raise RuntimeError("规则文件没有解析出有效数据，请确认是制表符分隔的 5 到 7 列。")
    return rows


def collect_files(folder: Path, allowed_extensions: set[str]) -> list[Path]:
    return sorted(
        [path for path in folder.iterdir() if path.is_file() and path.suffix.lower() in allowed_extensions],
        key=lambda item: item.name.lower(),
    )


def build_asset_index(folder: Path, allowed_extensions: set[str]) -> dict[str, list[Path]]:
    index: dict[str, list[Path]] = {}
    for path in collect_files(folder, allowed_extensions):
        key = slugify_name(path.stem)
        index.setdefault(key, []).append(path)
    return index


def find_asset(asset_index: dict[str, list[Path]], key: str, label: str, folder: Path) -> Path:
    slug = slugify_name(key)
    candidates = asset_index.get(slug, [])
    if candidates:
        return candidates[0]

    for candidate_key, paths in asset_index.items():
        if slug in candidate_key or candidate_key in slug:
            return paths[0]

    raise FileNotFoundError(f"未在 {folder} 找到 {label} 素材: {key}")


def optional_asset(
    asset_index: dict[str, list[Path]],
    key: str,
    label: str,
    folder: Path,
) -> Path | None:
    if not normalize_text(key):
        return None
    return find_asset(asset_index, key, label, folder)


def build_video_index(video_folder: Path) -> dict[str, dict[str, Path]]:
    index: dict[str, dict[str, Path]] = {}
    for path in collect_files(video_folder, VIDEO_EXTENSIONS):
        variant = detect_variant_code(path.stem)
        base_key = base_video_key(path.stem)
        index.setdefault(base_key, {})[variant] = path
    return index


def generate_tasks(
    video_folder: Path,
    rule_path: Path,
    wudihua_folder: Path,
    frame_folder: Path,
    pov_folder: Path,
    ending_folder: Path,
    output_dir: Path,
    pov_rule: str,
) -> list[VideoTask]:
    try:
        rule_rows = parse_rule_file(rule_path)
    except Exception as exc:
        raise RuntimeError(f"任务表解析阶段失败: {exc}") from exc

    try:
        video_index = build_video_index(video_folder)
    except Exception as exc:
        raise RuntimeError(f"视频目录扫描阶段失败: {exc}") from exc

    try:
        wudihua_index = build_asset_index(wudihua_folder, IMAGE_EXTENSIONS)
        frame_index = build_asset_index(frame_folder, IMAGE_EXTENSIONS)
        pov_index = build_asset_index(pov_folder, IMAGE_EXTENSIONS)
        ending_index = build_asset_index(ending_folder, VIDEO_EXTENSIONS)
    except Exception as exc:
        raise RuntimeError(f"素材目录扫描阶段失败: {exc}") from exc

    tasks: list[VideoTask] = []
    for row in rule_rows:
        try:
            variant_code = detect_variant_code(row.source_key)
            source_base_key = base_video_key(row.source_key)
            source_variants = video_index.get(source_base_key)
            if not source_variants or variant_code not in source_variants:
                raise FileNotFoundError(f"未找到对应视频: {row.source_key}")

            source_video = source_variants[variant_code]
            locale_tag = row.locale_tag

            overlays: list[OverlayAsset] = []

            wudihua_asset = optional_asset(wudihua_index, row.wudihua_key, "无敌话", wudihua_folder)
            if wudihua_asset:
                overlays.append(OverlayAsset(label="无敌话", path=wudihua_asset, expression=WUDIHUA_RULE))

            frame_asset = optional_asset(frame_index, row.frame_key, "右上角包边", frame_folder)
            if frame_asset:
                overlays.append(OverlayAsset(label="右上角包边", path=frame_asset, expression=FRAME_RULE, full_frame=True))

            pov_asset = optional_asset(pov_index, row.pov_key, "POV", pov_folder)
            if pov_asset:
                overlays.append(OverlayAsset(label="POV", path=pov_asset, expression=pov_rule))

            ending_video = optional_asset(ending_index, row.ending_key, "落版", ending_folder)
            output_name = resolve_output_name(row.output_name, source_video, locale_tag)
            resolved_output_dir = resolve_output_dir(
                output_dir,
                row.output_dir_rule,
                source_video,
                locale_tag,
                variant_code,
                output_name,
            )

            tasks.append(
                VideoTask(
                    row_number=row.row_number,
                    source_video=source_video,
                    overlays=overlays,
                    ending_video=ending_video,
                    ending_rule=ENDING_RULE,
                    output_dir=resolved_output_dir,
                    output_name=output_name,
                    locale_tag=locale_tag,
                    variant_code=variant_code,
                    rule_summary=f"{row.wudihua_key} | {row.frame_key} | {row.pov_key} | POV={pov_rule} | {row.ending_key}",
                )
            )
        except Exception as exc:
            raise RuntimeError(f"任务匹配阶段失败（第 {row.row_number} 行，视频键: {row.source_key}）: {exc}") from exc

    return tasks


def run_command(command: list[str], logger: Callable[[str], None]) -> None:
    logger("命令: " + " ".join(shlex.quote(part) for part in command))
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.stdout:
        logger(completed.stdout.rstrip())
    if completed.returncode != 0:
        raise RuntimeError(f"命令执行失败，退出码 {completed.returncode}")


def probe_video(ffprobe_path: str, video_path: Path) -> dict[str, object]:
    command = [
        ffprobe_path,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(video_path),
    ]
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"ffprobe 无法读取文件: {video_path}\n{completed.stderr.strip()}")
    return json.loads(completed.stdout)


def parse_video_profile(metadata: dict[str, object]) -> dict[str, object]:
    streams = metadata.get("streams", [])
    video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    audio_stream = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    if not video_stream:
        raise RuntimeError("未找到视频流。")

    frame_rate = str(video_stream.get("r_frame_rate", "30/1"))
    if frame_rate in {"0/0", "N/A"}:
        frame_rate = "30/1"

    return {
        "width": int(video_stream.get("width", 1920)),
        "height": int(video_stream.get("height", 1080)),
        "frame_rate": frame_rate,
        "has_audio": audio_stream is not None,
    }


def build_overlay_command(ffmpeg_path: str, task: VideoTask, output_path: Path, source_has_audio: bool) -> list[str]:
    command = [ffmpeg_path, "-y", "-i", str(task.source_video)]
    for overlay in task.overlays:
        command.extend(["-i", str(overlay.path)])

    silent_audio_index = None
    if not source_has_audio:
        silent_audio_index = len(task.overlays) + 1
        command.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])

    filter_parts: list[str] = []
    current_stream = "[0:v]"
    for index, overlay in enumerate(task.overlays, start=1):
        next_stream = f"[v{index}]"
        overlay_stream = f"[{index}:v]"
        position = "0:0" if overlay.full_frame else overlay.expression
        filter_parts.append(f"{current_stream}{overlay_stream}overlay={position}{next_stream}")
        current_stream = next_stream

    audio_map = "0:a?" if source_has_audio else f"{silent_audio_index}:a"
    command.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            current_stream,
            "-map",
            audio_map,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "192k",
            "-shortest",
            str(output_path),
        ]
    )
    return command


def build_endcard_command(
    ffmpeg_path: str,
    ffprobe_path: str,
    ending_video: Path,
    output_path: Path,
    target_width: int,
    target_height: int,
    target_frame_rate: str,
) -> list[str]:
    end_profile = parse_video_profile(probe_video(ffprobe_path, ending_video))
    has_audio = bool(end_profile["has_audio"])

    command = [ffmpeg_path, "-y", "-i", str(ending_video)]
    if not has_audio:
        command.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])

    command.extend(
        [
            "-vf",
            f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
            f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={target_frame_rate}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            target_frame_rate,
        ]
    )
    if has_audio:
        command.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k"])
    else:
        command.extend(["-shortest", "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k"])
    command.append(str(output_path))
    return command


def build_concat_command(ffmpeg_path: str, temp_main: Path, temp_end: Path, output_path: Path, target_frame_rate: str) -> list[str]:
    filter_complex = (
        f"[0:v]fps={target_frame_rate},format=yuv420p[v0];"
        f"[1:v]fps={target_frame_rate},format=yuv420p[v1];"
        "[0:a]aresample=48000,asetpts=N/SR/TB[a0];"
        "[1:a]aresample=48000,asetpts=N/SR/TB[a1];"
        "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"
    )
    return [
        ffmpeg_path,
        "-y",
        "-i",
        str(temp_main),
        "-i",
        str(temp_end),
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-b:a",
        "192k",
        str(output_path),
    ]


def process_task(
    ffmpeg_path: str,
    ffprobe_path: str,
    task: VideoTask,
    overwrite: bool,
    keep_temp: bool,
    logger: Callable[[str], None],
) -> Path:
    task.output_dir.mkdir(parents=True, exist_ok=True)
    final_output = task.output_dir / task.output_name
    if final_output.exists() and not overwrite:
        raise FileExistsError(f"输出文件已存在: {final_output}")

    source_profile = parse_video_profile(probe_video(ffprobe_path, task.source_video))
    source_width = int(source_profile["width"])
    source_height = int(source_profile["height"])
    source_frame_rate = str(source_profile["frame_rate"])
    source_has_audio = bool(source_profile["has_audio"])

    with tempfile.TemporaryDirectory(prefix="video_localize_") as temp_dir_raw:
        temp_dir = Path(temp_dir_raw)
        temp_main = temp_dir / "main_overlay.mp4"

        logger(f"开始处理第 {task.row_number} 条任务: {task.source_video.name} -> {task.locale_tag}")
        run_command(build_overlay_command(ffmpeg_path, task, temp_main, source_has_audio), logger)

        if task.ending_video:
            temp_end = temp_dir / "ending.mp4"
            run_command(
                build_endcard_command(
                    ffmpeg_path,
                    ffprobe_path,
                    task.ending_video,
                    temp_end,
                    source_width,
                    source_height,
                    source_frame_rate,
                ),
                logger,
            )
            run_command(build_concat_command(ffmpeg_path, temp_main, temp_end, final_output, source_frame_rate), logger)
        else:
            if final_output.exists():
                final_output.unlink()
            temp_main.replace(final_output)

        if keep_temp:
            saved_dir = task.output_dir / f"_temp_task_{task.row_number}_{task.locale_tag}"
            saved_dir.mkdir(parents=True, exist_ok=True)
            for child in temp_dir.iterdir():
                target = saved_dir / child.name
                if target.exists():
                    target.unlink()
                child.replace(target)

    return final_output


class VideoLocalizationApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1500x900")
        self.root.minsize(1260, 780)
        self.root.configure(bg=BG_COLOR)

        self.ffmpeg_var = tk.StringVar(value=DEFAULT_FFMPEG)
        self.rule_file_var = tk.StringVar()
        self.video_dir_var = tk.StringVar()
        self.wudihua_dir_var = tk.StringVar(value=DEFAULT_WUDIHUA_DIR)
        self.frame_dir_var = tk.StringVar(value=DEFAULT_FRAME_DIR)
        self.pov_dir_var = tk.StringVar(value=DEFAULT_POV_DIR)
        self.ending_dir_var = tk.StringVar(value=DEFAULT_ENDING_DIR)
        self.output_dir_var = tk.StringVar()
        self.pov_align_var = tk.StringVar(value=DEFAULT_POV_ALIGN)
        self.pov_margin_x_var = tk.StringVar(value=DEFAULT_POV_MARGIN_X)
        self.pov_margin_y_var = tk.StringVar(value=DEFAULT_POV_MARGIN_Y)
        self.pov_start_var = tk.StringVar(value=DEFAULT_POV_START)
        self.pov_end_var = tk.StringVar(value=DEFAULT_POV_END)
        self.status_var = tk.StringVar(value="等待加载规则任务")
        self.overwrite_var = tk.BooleanVar(value=True)
        self.keep_temp_var = tk.BooleanVar(value=False)

        self.tasks: list[VideoTask] = []
        self.worker_thread: threading.Thread | None = None
        self.log_queue: queue.Queue[tuple[str, str]] = queue.Queue()

        self._build_style()
        self._build_ui()
        self._load_config()
        self._poll_log_queue()

    def _build_style(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", background=BG_COLOR, foreground=TEXT_COLOR, font=("Microsoft YaHei UI", 10))
        style.configure("App.TFrame", background=BG_COLOR)
        style.configure("Card.TFrame", background=PANEL_COLOR)
        style.configure("Title.TLabel", background=BG_COLOR, foreground=TEXT_COLOR, font=("Microsoft YaHei UI", 24, "bold"))
        style.configure("Hint.TLabel", background=BG_COLOR, foreground=MUTED_TEXT, font=("Consolas", 10))
        style.configure("CardTitle.TLabel", background=PANEL_COLOR, foreground=ACCENT, font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("CardText.TLabel", background=PANEL_COLOR, foreground=MUTED_TEXT, font=("Microsoft YaHei UI", 10))
        style.configure("Primary.TButton", background=ACCENT, foreground="#00121d", padding=(16, 10), borderwidth=0, font=("Microsoft YaHei UI", 10, "bold"))
        style.map("Primary.TButton", background=[("active", "#7fe4ff"), ("disabled", "#40556d")], foreground=[("disabled", "#c4d0e2")])
        style.configure("Secondary.TButton", background=PANEL_ALT, foreground=ACCENT_2, padding=(14, 8), borderwidth=1, relief="solid", font=("Consolas", 10, "bold"))
        style.map("Secondary.TButton", background=[("active", "#22314f")], foreground=[("active", "#b4ffe0")])
        style.configure("Path.TEntry", fieldbackground=ENTRY_BG, foreground=TEXT_COLOR, padding=8)
        style.configure("Neon.TCheckbutton", background=PANEL_COLOR, foreground=MUTED_TEXT, font=("Microsoft YaHei UI", 10))
        style.map("Neon.TCheckbutton", background=[("active", PANEL_COLOR)], foreground=[("active", TEXT_COLOR), ("selected", ACCENT_2)])
        style.configure("Treeview", background="#0b1422", fieldbackground="#0b1422", foreground=TEXT_COLOR, rowheight=34, font=("Microsoft YaHei UI", 10), borderwidth=0)
        style.map("Treeview", background=[("selected", "#1b3750")], foreground=[("selected", "#ffffff")])
        style.configure("Treeview.Heading", background=PANEL_ALT, foreground=ACCENT_2, font=("Consolas", 10, "bold"), borderwidth=0)

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=BG_COLOR, padx=16, pady=16)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(2, weight=1)
        outer.grid_rowconfigure(3, weight=1)

        header = ttk.Frame(outer, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        ttk.Label(header, text=APP_TITLE, style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="扫描视频目录 + 按规则文件自动匹配无敌话 / 包边 / POV / 落版，批量生成 H/S/F 多版本",
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(header, textvariable=self.status_var, style="Hint.TLabel").grid(row=0, column=1, rowspan=2, sticky="e")

        config_card = ttk.Frame(outer, style="Card.TFrame", padding=14)
        config_card.grid(row=1, column=0, sticky="ew", pady=(16, 14))
        config_card.grid_columnconfigure(1, weight=1)
        config_card.grid_columnconfigure(4, weight=1)

        ttk.Label(config_card, text="基础输入", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))
        self._add_path_row(config_card, 1, "ffmpeg 路径", self.ffmpeg_var, self.choose_ffmpeg, is_dir=False)
        self._add_path_row(config_card, 2, "规则文件", self.rule_file_var, self.choose_rule_file, is_dir=False)
        self._add_path_row(config_card, 3, "视频文件夹", self.video_dir_var, self.choose_video_dir, is_dir=True)
        self._add_path_row(config_card, 4, "无敌话文件夹", self.wudihua_dir_var, self.choose_wudihua_dir, is_dir=True)
        self._add_path_row(config_card, 5, "右上角包边文件夹", self.frame_dir_var, self.choose_frame_dir, is_dir=True)
        self._add_path_row(config_card, 6, "POV 文件夹", self.pov_dir_var, self.choose_pov_dir, is_dir=True)
        self._add_path_row(config_card, 7, "落版文件夹", self.ending_dir_var, self.choose_ending_dir, is_dir=True)
        self._add_path_row(config_card, 8, "输出目录", self.output_dir_var, self.choose_output_dir, is_dir=True)
        self._build_pov_controls(config_card, 9)

        ttk.Checkbutton(config_card, text="允许覆盖同名输出", variable=self.overwrite_var, style="Neon.TCheckbutton").grid(row=11, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Checkbutton(config_card, text="保留中间文件", variable=self.keep_temp_var, style="Neon.TCheckbutton").grid(row=11, column=2, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(config_card, text="加载任务", style="Secondary.TButton", command=self.load_tasks).grid(row=11, column=4, sticky="e")

        table_card = ttk.Frame(outer, style="Card.TFrame", padding=14)
        table_card.grid(row=2, column=0, sticky="nsew", pady=(0, 14))
        table_card.grid_columnconfigure(0, weight=1)
        table_card.grid_rowconfigure(1, weight=1)

        top_bar = ttk.Frame(table_card, style="Card.TFrame")
        top_bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        top_bar.grid_columnconfigure(0, weight=1)
        ttk.Label(top_bar, text="任务预览", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(top_bar, text="开始批量处理", style="Primary.TButton", command=self.start_processing).grid(row=0, column=1, sticky="e")

        columns = ("row", "variant", "source", "locale", "assets", "output")
        self.tree = ttk.Treeview(table_card, columns=columns, show="headings")
        headings = {
            "row": "任务",
            "variant": "尺寸",
            "source": "主视频",
            "locale": "语言",
            "assets": "素材组合",
            "output": "输出文件",
        }
        widths = {"row": 70, "variant": 70, "source": 230, "locale": 80, "assets": 520, "output": 280}
        anchors = {"row": tk.CENTER, "variant": tk.CENTER, "locale": tk.CENTER}
        for key, title in headings.items():
            self.tree.heading(key, text=title)
            self.tree.column(key, width=widths[key], anchor=anchors.get(key, tk.W))

        tree_scroll = ttk.Scrollbar(table_card, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.grid(row=1, column=0, sticky="nsew")
        tree_scroll.grid(row=1, column=1, sticky="ns")

        log_card = ttk.Frame(outer, style="Card.TFrame", padding=14)
        log_card.grid(row=3, column=0, sticky="nsew")
        log_card.grid_columnconfigure(0, weight=1)
        log_card.grid_rowconfigure(1, weight=1)
        ttk.Label(log_card, text="执行日志", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))

        self.log_text = tk.Text(
            log_card,
            bg="#07101d",
            fg=TEXT_COLOR,
            insertbackground=ACCENT,
            relief=tk.FLAT,
            font=("Consolas", 10),
            wrap=tk.WORD,
            padx=10,
            pady=10,
        )
        log_scroll = ttk.Scrollbar(log_card, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.grid(row=1, column=0, sticky="nsew")
        log_scroll.grid(row=1, column=1, sticky="ns")

    def _add_path_row(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        variable: tk.StringVar,
        command: Callable[[], None],
        is_dir: bool,
    ) -> None:
        ttk.Label(parent, text=label, style="CardText.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Entry(parent, textvariable=variable, style="Path.TEntry").grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
        ttk.Button(parent, text="浏览", style="Secondary.TButton", command=command).grid(row=row, column=4, sticky="e", padx=(12, 0), pady=4)

    def _add_text_row(self, parent: ttk.Frame, row: int, label: str, variable: tk.StringVar) -> None:
        ttk.Label(parent, text=label, style="CardText.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Entry(parent, textvariable=variable, style="Path.TEntry").grid(row=row, column=1, columnspan=4, sticky="ew", pady=4)

    def _build_pov_controls(self, parent: ttk.Frame, start_row: int) -> None:
        ttk.Label(parent, text="POV 位置设置", style="CardText.TLabel").grid(row=start_row, column=0, sticky="w", padx=(0, 10), pady=4)

        align_combo = ttk.Combobox(
            parent,
            textvariable=self.pov_align_var,
            values=["居中", "左对齐", "右对齐"],
            state="readonly",
        )
        align_combo.grid(row=start_row, column=1, sticky="ew", pady=4)

        ttk.Label(parent, text="左右偏移(px)", style="CardText.TLabel").grid(row=start_row, column=2, sticky="e", padx=(10, 6), pady=4)
        ttk.Entry(parent, textvariable=self.pov_margin_x_var, style="Path.TEntry", width=10).grid(row=start_row, column=3, sticky="ew", pady=4)

        ttk.Label(parent, text="上边距(px)", style="CardText.TLabel").grid(row=start_row + 1, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Entry(parent, textvariable=self.pov_margin_y_var, style="Path.TEntry").grid(row=start_row + 1, column=1, sticky="ew", pady=4)

        time_frame = ttk.Frame(parent, style="Card.TFrame")
        time_frame.grid(row=start_row + 1, column=2, columnspan=3, sticky="ew", pady=4)
        ttk.Label(time_frame, text="开始时间(s)", style="CardText.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(time_frame, textvariable=self.pov_start_var, style="Path.TEntry", width=10).pack(side=tk.LEFT)
        ttk.Label(time_frame, text="结束时间(s)", style="CardText.TLabel").pack(side=tk.LEFT, padx=(12, 6))
        ttk.Entry(time_frame, textvariable=self.pov_end_var, style="Path.TEntry", width=10).pack(side=tk.LEFT)

    def choose_ffmpeg(self) -> None:
        path = filedialog.askopenfilename(title="选择 ffmpeg.exe", filetypes=[("ffmpeg", "ffmpeg.exe"), ("All Files", "*.*")])
        if path:
            self.ffmpeg_var.set(path)

    def choose_rule_file(self) -> None:
        path = filedialog.askopenfilename(title="选择规则文件", filetypes=[("CSV/TSV", "*.csv *.txt *.tsv"), ("All Files", "*.*")])
        if path:
            self.rule_file_var.set(path)

    def choose_video_dir(self) -> None:
        path = filedialog.askdirectory(title="选择视频文件夹")
        if path:
            self.video_dir_var.set(path)

    def choose_wudihua_dir(self) -> None:
        path = filedialog.askdirectory(title="选择无敌话文件夹")
        if path:
            self.wudihua_dir_var.set(path)

    def choose_frame_dir(self) -> None:
        path = filedialog.askdirectory(title="选择右上角包边文件夹")
        if path:
            self.frame_dir_var.set(path)

    def choose_pov_dir(self) -> None:
        path = filedialog.askdirectory(title="选择 POV 文件夹")
        if path:
            self.pov_dir_var.set(path)

    def choose_ending_dir(self) -> None:
        path = filedialog.askdirectory(title="选择落版文件夹")
        if path:
            self.ending_dir_var.set(path)

    def choose_output_dir(self) -> None:
        path = filedialog.askdirectory(title="选择输出目录")
        if path:
            self.output_dir_var.set(path)

    def _save_config(self) -> None:
        payload = {
            "ffmpeg_path": self.ffmpeg_var.get().strip(),
            "rule_file": self.rule_file_var.get().strip(),
            "video_dir": self.video_dir_var.get().strip(),
            "wudihua_dir": self.wudihua_dir_var.get().strip(),
            "frame_dir": self.frame_dir_var.get().strip(),
            "pov_dir": self.pov_dir_var.get().strip(),
            "ending_dir": self.ending_dir_var.get().strip(),
            "output_dir": self.output_dir_var.get().strip(),
            "pov_align": self.pov_align_var.get().strip(),
            "pov_margin_x": self.pov_margin_x_var.get().strip(),
            "pov_margin_y": self.pov_margin_y_var.get().strip(),
            "pov_start": self.pov_start_var.get().strip(),
            "pov_end": self.pov_end_var.get().strip(),
            "overwrite": self.overwrite_var.get(),
            "keep_temp": self.keep_temp_var.get(),
        }
        CONFIG_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _load_config(self) -> None:
        if not CONFIG_FILE.exists():
            return
        try:
            payload = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        self.ffmpeg_var.set(payload.get("ffmpeg_path", self.ffmpeg_var.get()))
        self.rule_file_var.set(payload.get("rule_file", ""))
        self.video_dir_var.set(payload.get("video_dir", ""))
        self.wudihua_dir_var.set(payload.get("wudihua_dir", DEFAULT_WUDIHUA_DIR))
        self.frame_dir_var.set(payload.get("frame_dir", DEFAULT_FRAME_DIR))
        self.pov_dir_var.set(payload.get("pov_dir", DEFAULT_POV_DIR))
        self.ending_dir_var.set(payload.get("ending_dir", DEFAULT_ENDING_DIR))
        self.output_dir_var.set(payload.get("output_dir", ""))
        self.pov_align_var.set(payload.get("pov_align", DEFAULT_POV_ALIGN))
        self.pov_margin_x_var.set(payload.get("pov_margin_x", DEFAULT_POV_MARGIN_X))
        self.pov_margin_y_var.set(payload.get("pov_margin_y", DEFAULT_POV_MARGIN_Y))
        self.pov_start_var.set(payload.get("pov_start", DEFAULT_POV_START))
        self.pov_end_var.set(payload.get("pov_end", DEFAULT_POV_END))
        self.overwrite_var.set(bool(payload.get("overwrite", True)))
        self.keep_temp_var.set(bool(payload.get("keep_temp", False)))

    def set_status(self, message: str) -> None:
        self.root.after(0, lambda: self.status_var.set(message))

    def log(self, message: str, level: str = "info") -> None:
        self.log_queue.put((level, message))

    def _poll_log_queue(self) -> None:
        try:
            while True:
                level, message = self.log_queue.get_nowait()
                prefix = {"info": "[INFO]", "warn": "[WARN]", "error": "[ERROR]"}.get(level, "[INFO]")
                self.log_text.insert(tk.END, f"{prefix} {message}\n")
                self.log_text.see(tk.END)
        except queue.Empty:
            pass
        self.root.after(150, self._poll_log_queue)

    def load_tasks(self) -> None:
        required_paths = {
            "规则文件": self.rule_file_var.get().strip(),
            "视频文件夹": self.video_dir_var.get().strip(),
            "无敌话文件夹": self.wudihua_dir_var.get().strip(),
            "右上角包边文件夹": self.frame_dir_var.get().strip(),
            "POV 文件夹": self.pov_dir_var.get().strip(),
            "落版文件夹": self.ending_dir_var.get().strip(),
            "输出目录": self.output_dir_var.get().strip(),
        }
        missing = [label for label, value in required_paths.items() if not value]
        if missing:
            messagebox.showwarning("缺少输入", "请先补全这些路径:\n" + "\n".join(missing))
            return

        try:
            pov_rule = build_pov_rule(
                self.pov_align_var.get(),
                self.pov_margin_x_var.get(),
                self.pov_margin_y_var.get(),
                self.pov_start_var.get(),
                self.pov_end_var.get(),
            )
            self.tasks = generate_tasks(
                video_folder=Path(self.video_dir_var.get().strip()),
                rule_path=Path(self.rule_file_var.get().strip()),
                wudihua_folder=Path(self.wudihua_dir_var.get().strip()),
                frame_folder=Path(self.frame_dir_var.get().strip()),
                pov_folder=Path(self.pov_dir_var.get().strip()),
                ending_folder=Path(self.ending_dir_var.get().strip()),
                output_dir=Path(self.output_dir_var.get().strip()),
                pov_rule=pov_rule,
            )
        except Exception as exc:
            messagebox.showerror("加载失败", str(exc))
            self.set_status("规则加载失败")
            return

        for item in self.tree.get_children():
            self.tree.delete(item)
        for task in self.tasks:
            self.tree.insert(
                "",
                tk.END,
                values=(
                    task.row_number,
                    task.variant_code,
                    task.source_video.name,
                    task.locale_tag,
                    task.rule_summary,
                    task.output_name,
                ),
            )

        self._save_config()
        self.set_status(f"已加载 {len(self.tasks)} 条任务")
        self.log(f"规则解析完成，共生成 {len(self.tasks)} 条任务。")

    def start_processing(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showinfo("处理中", "当前已有任务在执行，请等待完成。")
            return
        if not self.tasks:
            messagebox.showwarning("没有任务", "请先加载任务。")
            return

        ffmpeg_path = self.ffmpeg_var.get().strip() or DEFAULT_FFMPEG
        if ffmpeg_path.lower().endswith(".exe"):
            candidate = Path(ffmpeg_path).with_name("ffprobe.exe")
            ffprobe_path = str(candidate) if candidate.exists() else DEFAULT_FFPROBE
        else:
            ffprobe_path = DEFAULT_FFPROBE

        overwrite = self.overwrite_var.get()
        keep_temp = self.keep_temp_var.get()
        self._save_config()
        self.set_status("正在批量处理...")

        def worker() -> None:
            success_count = 0
            for task in self.tasks:
                try:
                    output_path = process_task(
                        ffmpeg_path=ffmpeg_path,
                        ffprobe_path=ffprobe_path,
                        task=task,
                        overwrite=overwrite,
                        keep_temp=keep_temp,
                        logger=lambda msg, row=task.row_number: self.log(f"任务 {row}: {msg}"),
                    )
                    success_count += 1
                    self.log(f"输出完成: {output_path}")
                except Exception as exc:
                    self.log(f"任务 {task.row_number} 失败: {exc}", level="error")

            final_status = f"处理结束，成功 {success_count}/{len(self.tasks)}"
            self.set_status(final_status)
            self.log(final_status)

        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()


def main() -> None:
    root = tk.Tk()
    VideoLocalizationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
