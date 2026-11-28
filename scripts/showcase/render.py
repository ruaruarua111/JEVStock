"""Render the reviewed female-voice showcase from archived screenshots and narration.

This tool does not call research models or speech services. Audio generation and
alignment are explicit commands in audio.py; intermediate files stay in runtime.
"""

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "docs/demo/decision-workbench"
OUT = ROOT / "runtime/showcase-video"
STORY = []
W, H, FPS, SR = 1920, 1080, 24, 24000
VIDEO_NAME = "showcase.mp4"
FFMPEG = "ffmpeg"
FONT = BOLD = None
BG = "#0a1323"
PANEL = "#132139"
WHITE = "#edf4ff"
MUTED = "#a4b5ce"
BLUE = "#82b2ff"
TEAL = "#70d9cd"
RED = "#ff8d91"
GREEN = "#72d8b0"


def find_font(explicit: Path | None, bold: bool = False) -> str:
    if explicit is not None:
        if not explicit.is_file():
            raise ValueError(f"Font does not exist: {explicit}")
        return str(explicit)
    candidates = []
    if os.environ.get("WINDIR"):
        candidates.append(Path(os.environ["WINDIR"]) / "Fonts" / ("msyhbd.ttc" if bold else "msyh.ttc"))
    candidates.append(
        Path("/usr/share/fonts/opentype/noto")
        / ("NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc")
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise ValueError("Provide --font and --bold-font pointing to Chinese-capable font files")


@lru_cache(None)
def font(size, bold=False):
    return ImageFont.truetype(BOLD if bold else FONT, size)


def text(im, xy, s, size=30, fill=WHITE, bold=False, anchor=None):
    ImageDraw.Draw(im).text(xy, s, font=font(size, bold), fill=fill, anchor=anchor, spacing=14)


def wrap(s, size, width, bold=False):
    lines = []
    line = ""
    f = font(size, bold)
    for ch in s:
        if ch == "\n":
            lines.append(line)
            line = ""
            continue
        if line and f.getlength(line + ch) > width:
            lines.append(line)
            line = ch
        else:
            line += ch
    if line:
        lines.append(line)
    return lines


def paragraph(im, s, x, y, size, width, fill=WHITE, bold=False, spacing=16):
    lines = wrap(s, size, width, bold)
    for line in lines:
        text(im, (x, y), line, size, fill, bold)
        y += size + spacing
    return y


def box(im, rect, fill=PANEL, radius=22, outline=None, width=1):
    ImageDraw.Draw(im).rounded_rectangle(rect, radius, fill=fill, outline=outline, width=width)


def label(im, xy, s, color=BLUE, size=24):
    x, y = xy
    ww = int(font(size).getlength(s)) + 32
    box(im, (x, y, x + ww, y + 48), "#192d49", 12)
    text(im, (x + 16, y + 7), s, size, color)


@lru_cache(None)
def shot(name):
    return Image.open(SHOTS / name).convert("RGB")


def screenshot(im, name, crop, rect, caption="项目实测界面", fit="contain"):
    x, y, w, h = rect
    box(im, (x - 3, y - 51, x + w + 3, y + h + 3), "#233653", 20)
    text(im, (x + 22, y - 39), caption, 22, MUTED)
    for i, c in enumerate(["#6c87ae", "#6d8fba", "#82b2ff"]):
        ImageDraw.Draw(im).ellipse((x + w - 78 + i * 20, y - 32, x + w - 70 + i * 20, y - 24), fill=c)
    src = shot(name).crop(crop)
    if fit == "cover":
        src = ImageOps.fit(src, (w, h), Image.Resampling.LANCZOS)
    else:
        scaled = ImageOps.contain(src, (w, h), Image.Resampling.LANCZOS)
        src = Image.new("RGB", (w, h), "#f4f6f9")
        src.paste(scaled, ((w - scaled.width) // 2, (h - scaled.height) // 2))
    im.paste(src, (x, y))


def base(idx):
    # A quiet grid supports the technical tone without implying invented market data.
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    for x in range(0, W, 80):
        d.line((x, 0, x, H), fill="#101d30")
    for y in range(0, H, 80):
        d.line((0, y, W, y), fill="#101d30")
    d.rectangle((0, 0, W, 100), fill=BG)
    text(im, (76, 28), "JEVStock", 32, WHITE, True)
    text(im, (282, 36), "回购事件研究与模拟决策", 23, MUTED)
    text(im, (1840, 38), "项目实测记录演示  /  DeepSeek 海星配音", 21, MUTED, anchor="ra")
    d.line((76, 99, 1844, 99), fill="#31445e", width=1)
    s = STORY[idx]
    text(im, (76, 126), s["chapter"], 26, BLUE, True)
    text(im, (1844, 132), f"{idx + 1:02d} / {len(STORY):02d}", 23, MUTED, anchor="ra")
    d.rectangle((0, 945, W, H), fill=BG)
    text(im, (76, 1051), "项目实测界面与运行记录 · 公告研究 → 风险决策 → 模拟与对照", 17, "#8196b3")
    return im


def left(im, title, notes):
    paragraph(im, title, 76, 228, 48, 420, WHITE, True, 16)
    for i, (a, b) in enumerate(notes):
        yy = 475 + i * 127
        text(im, (80, yy), a, 24, BLUE, True)
        paragraph(im, b, 80, yy + 40, 26, 404, MUTED, False, 9)


def arrow(im, x1, y1, x2, y2, color=BLUE, width=3):
    d = ImageDraw.Draw(im)
    d.line((x1, y1, x2, y2), fill=color, width=width)
    ang = math.atan2(y2 - y1, x2 - x1)
    l = 13
    d.polygon(
        [
            (x2, y2),
            (x2 - l * math.cos(ang - 0.5), y2 - l * math.sin(ang - 0.5)),
            (x2 - l * math.cos(ang + 0.5), y2 - l * math.sin(ang + 0.5)),
        ],
        fill=color,
    )


def slide(idx, j):
    im = base(idx)
    s = STORY[idx]
    sid = s["id"]
    d = ImageDraw.Draw(im)
    if sid == "intro":
        text(im, (76, 221), "JEVStock", 100, WHITE, True)
        paragraph(im, "让回购公告\n成为可核验的决策依据", 80, 363, 53, 780, WHITE, True, 22)
        text(im, (84, 548), "一份公告，究竟改变了什么？", 34, BLUE)
        label(im, (82, 626), "真实历史案例", TEAL)
        label(im, (310, 626), "可追溯证据")
        label(im, (538, 626), "模拟交易")
        screenshot(im, "home.png", (211, 115, 1236, 1080), (970, 260, 864, 580), "项目工作台 · 已保存界面")
        for k, name in enumerate(["资料", "事件", "决策", "对照", "账户"]):
            x = 84 + k * 157
            box(im, (x, 785, x + 130, 866), "#192d49", 16, BLUE if k == j else None, 2)
            text(im, (x + 65, 808), name, 29, WHITE, True, "ma")
            if k < 4:
                arrow(im, x + 134, 826, x + 152, 826)
    elif sid == "data":
        left(
            im,
            "换公司，\n只换数据",
            [
                ("双入口", "上传文件 / 定向联网"),
                ("同一资料契约", "公告、行情与交易日历"),
                ("能力检查", "来源、版本、缺项可查"),
            ],
        )
        if j == 0:
            screenshot(
                im,
                "import.png",
                (197, 145, 1040, 746),
                (555, 265, 1278, 651),
                "资料接入 · 上传格式、公司搜索与日期",
            )
        else:
            screenshot(
                im, "data.png", (232, 218, 1212, 701), (555, 281, 1278, 630), "贵州茅台 600519 · 实测资料能力"
            )
            label(im, (601, 819), "公告已就绪 · 历史交易状态待补齐", TEAL)
    elif sid == "research":
        left(
            im,
            "先限定时间，\n再核验事实",
            [
                ("输入边界", "公司池 + 历史截至日"),
                ("语义计算", "同轮配对 + 状态核验"),
                ("完整记录", "SQL、调用次数与原文"),
            ],
        )
        if j == 1:
            box(im, (570, 264, 1816, 450), PANEL, 24, "#344e70")
            text(im, (615, 293), "JEVDB", 49, BLUE, True)
            text(im, (615, 369), "键筛选 · 语义配对 · 状态核验", 32, WHITE)
            d.line((1193, 450, 1193, 509), fill=BLUE, width=3)
            d.line((875, 509, 1510, 509), fill=BLUE, width=3)
            arrow(im, 875, 509, 875, 567)
            arrow(im, 1510, 509, 1510, 567)
            for k, (a, b, c) in enumerate(
                [("快速通道", "DeepSeek", "直接核验"), ("深度通道", "Laya → Codex", "初判 + 慢核验")]
            ):
                x = 570 + k * 636
                box(im, (x, 575, x + 610, 813), PANEL, 24, "#344e70")
                text(im, (x + 35, 602), a, 35, WHITE, True)
                text(im, (x + 35, 666), b, 39, BLUE, True)
                text(im, (x + 35, 736), c, 29, MUTED)
            text(im, (600, 865), "按所选通道执行 · 保存各自查询与实际调用记录", 26, MUTED)
        else:
            screenshot(
                im,
                "research.png",
                (236, 216, 1418, 790) if j == 0 else (236, 798, 1418, 1497),
                (555, 265, 1278, 651),
                "上汽集团 600104 · 历史研究与核验记录",
            )
    elif sid == "evidence":
        left(
            im,
            "同一家公司，\n不同历史状态",
            [
                ("2024-06-07", "当时可见：实施中"),
                ("2024-06-14", "完成公告进入可见范围"),
                ("日期分开处理", "实际发生 / 披露 / 可见"),
            ],
        )
        if j == 1:
            screenshot(
                im, "evidence.png", (426, 110, 1005, 946), (569, 265, 1250, 651), "公告原文 · 已保存证据弹窗"
            )
        else:
            screenshot(
                im,
                "research.png",
                (252, 805, 1405, 1295),
                (555, 305, 1278, 543),
                "截至 2024-06-14 的真实核验结果",
            )
            label(im, (588, 867), "状态、所属方案与原文逐项核对", TEAL)
    elif sid == "decision":
        left(
            im,
            "动作与数量，\n都有计算依据",
            [
                ("事件门槛", "实际执行且仍在实施"),
                ("数量约束", "波动、现金与仓位预算"),
                ("2024-06-12", "案例建议：买入 1,200 股"),
            ],
        )
        screenshot(
            im,
            "decisions.png",
            (247, 183, 1394, 888) if j != 2 else (253, 466, 1395, 987),
            (555, 265, 1278, 651),
            "上汽集团 600104 · 真实建议与计算依据",
        )
    elif sid == "review":
        left(
            im,
            "AI 辅助入场，\n用户确认委托",
            [
                ("复核输入", "事件证据与行情条件"),
                ("复核结果", "确认入场 / 暂缓入场"),
                ("用户操作", "采纳建议，核对并提交"),
            ],
        )
        if j == 0:
            screenshot(
                im,
                "decisions.png",
                (252, 340, 1390, 891),
                (555, 305, 1278, 617),
                "可选 AI 入场复核 · 已保存结果",
            )
        else:
            screenshot(
                im,
                "pending-order.png",
                (236, 242, 1405, 789),
                (555, 300, 1278, 598),
                "建议交接示例 · 建议链路验收账户",
            )
    elif sid == "account":
        left(
            im,
            "从建议到成交，\n账本逐项记录",
            [
                ("执行时序", "提交委托 → 推进交易日"),
                ("账户约束", "冻结、费用、可卖数量、T+1"),
                ("来源说明", "此处为独立模拟账户示例"),
            ],
        )
        if j == 0:
            screenshot(
                im,
                "accounts.png",
                (237, 348, 1417, 1107),
                (555, 259, 1278, 657),
                "独立模拟账户成交示例 · HTML 界面验收账户",
            )
        else:
            screenshot(
                im,
                "accounts.png",
                (239, 1383, 1406, 1629),
                (555, 465, 1278, 270),
                "独立模拟账户 · 实际保存的订单与成交",
            )
            for k, (a, b) in enumerate(
                [("买入委托", "06-12 → 06-13 成交"), ("卖出委托", "06-14 → 06-17 成交")]
            ):
                x = 565 + k * 640
                box(im, (x, 263, x + 600, 385), PANEL, 18)
                text(im, (x + 28, 279), a, 25, MUTED)
                text(im, (x + 28, 322), b, 32, BLUE, True)
            label(im, (610, 805), "成交价与委托限价分别记录", TEAL)
    elif sid == "backtest":
        left(
            im,
            "同一行情，\n比较不同规则",
            [
                ("基础四组", "现金 / 持有 / 价格 / 公告"),
                ("统一执行", "相同费用与撮合规则"),
                ("可选第五组", "独立比较 AI 入场复核"),
            ],
        )
        screenshot(
            im,
            "backtest.png",
            (238, 128, 1210, 620) if j in (0, 2) else (255, 636, 1201, 1255),
            (555, 271, 1278, 644),
            "历史对照 · 上汽 2024-06-03 至 06-21",
        )
    elif sid == "results":
        text(im, (78, 206), "公告如何影响这次交易", 53, WHITE, True)
        text(im, (82, 288), "上汽集团 600104  ·  2024-06-03 至 06-21  ·  初始资金 ¥100,000", 29, MUTED)
        results = json.loads((SHOTS / "results.json").read_text(encoding="utf-8"))
        groupmap = {x["group"]: x for x in results["groups"]}
        names = [("events", "公告 + 行情"), ("price", "价格规则"), ("buy_hold", "买入持有"), ("cash", "现金")]
        for k, (key, name) in enumerate(names):
            x = 80 + k * 449
            box(im, (x, 378, x + 423, 672), PANEL, 24, "#3b587c" if k == 0 else "#243954", 2)
            text(im, (x + 28, 408), name, 31, WHITE, True)
            g = groupmap[key]
            v = g["pnl_fen"] / 100
            c = RED if v > 0 else GREEN if v < 0 else MUTED
            text(im, (x + 28, 475), f"{v:+,.2f}" if v else "0.00", 54, c, True)
            text(im, (x + 30, 553), "净收益 / 元", 23, MUTED)
            text(
                im,
                (x + 30, 610),
                f"成交 {g['filled_orders']} 笔  ·  费用 {g['fees_fen'] / 100:.2f} 元",
                22,
                MUTED,
            )
        box(im, (80, 712, 1840, 794), "#15312e", 18)
        text(im, (112, 733), "AI 复核组：1 次复核 · 0 项动作差异 · 与公告组结果相同", 31, TEAL, True)
        text(im, (84, 850), "同一公司、区间与参数下，逐笔比较动作、费用和收益。", 30, MUTED)
        text(im, (84, 910), "结果取自 results.json 与 validation.json；金额已扣费用。", 21, MUTED)
    elif sid == "difference":
        text(im, (78, 206), "公告改变了哪一步？", 58, WHITE, True)
        label(im, (81, 300), "2024-06-14 · 收盘后决策", TEAL)
        for k, (title, action, detail, color) in enumerate(
            [
                ("价格与风控规则", "持有", "尚未触发价格退出条件", BLUE),
                ("同样规则 + 公告", "卖出 1,200 股", "持仓对应的回购轮次已完成", TEAL),
            ]
        ):
            x = 80 + k * 904
            box(im, (x, 394, x + 855, 668), PANEL, 24, "#344e70", 2)
            text(im, (x + 38, 423), title, 31, MUTED)
            text(im, (x + 38, 484), action, 66, color, True)
            text(im, (x + 40, 599), detail, 29, WHITE)
        arrow(im, 935, 530, 979, 530, TEAL, 4)
        box(im, (80, 717, 1840, 852), "#1a2d49", 22)
        text(im, (118, 742), "下一交易日 · 2024-06-17", 30, BLUE, True)
        text(im, (118, 792), "公告组成交：卖出 1,200 股，成交价 14.24 元 / 股", 31, WHITE)
        text(im, (84, 895), "真实差异记录解读 · results.json / differences 与 fills", 23, MUTED)
    elif sid == "outro":
        if j == 0:
            left(
                im,
                "结果可恢复，\n依据可追溯",
                [
                    ("持久化记录", "研究 / 建议 / 历史实验"),
                    ("重新打开结果", "读取已保存记录"),
                    ("导出留存", "JSON 与来源信息"),
                ],
            )
            screenshot(
                im,
                "history.png",
                (235, 133, 1410, 828),
                (555, 265, 1278, 651),
                "运行记录 · 打开已完成结果，无需重跑模型",
            )
        else:
            text(im, (78, 211), "JEVStock", 96, WHITE, True)
            text(im, (82, 350), "让公告信息的价值，可以被解释和检验。", 44, BLUE, True)
            for k, (a, b) in enumerate(
                [
                    ("数据可替换", "新公司使用同一资料契约"),
                    ("依据可追溯", "从动作回到行情与公告"),
                    ("作用可对照", "比较有无公告时的决策"),
                ]
            ):
                x = 82 + k * 599
                box(im, (x, 475, x + 565, 708), PANEL, 24, "#344e70")
                text(im, (x + 35, 508), f"0{k + 1}", 31, BLUE, True)
                text(im, (x + 35, 562), a, 42, WHITE, True)
                text(im, (x + 36, 642), b, 25, MUTED)
            text(im, (84, 780), "上交所普通主板 A 股 · 多公司历史研究与模拟交易", 32, MUTED)
            text(im, (84, 838), "证据贯穿研究与决策，结果可以恢复、导出和继续对照。", 28, MUTED)
            text(im, (84, 902), "基于本地项目与仓库保存的实测记录制作", 22, MUTED)
    return im


def writewav(path, a):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(np.clip(a, -32760, 32760).astype("<i2").tobytes())


def prepare_deepseek():
    """Keep whole paragraphs intact; visuals follow the verified natural pauses."""
    alignment = json.loads((OUT / "deepseek-stella-alignment.json").read_text(encoding="utf-8"))
    if len(alignment) != len(STORY):
        raise ValueError("Wait for all ASR alignments")
    timeline = []
    parts = []
    cursor_frames = 0
    for i, (scene, record) in enumerate(zip(STORY, alignment)):
        if record["id"] != scene["id"]:
            raise ValueError("Alignment order must match the reviewed storyboard")
        wav_path = OUT / "deepseek-audio" / "stella" / f"{scene['id']}.wav"
        if record.get("audio_sha256") != hashlib.sha256(wav_path.read_bytes()).hexdigest():
            raise ValueError(f"Stale alignment for {scene['id']}; run audio.py align")
        expected = "".join(
            line.replace("JEVStock", "J E V Stock").replace("JEVDB", "J E V D B").replace("Laya", "拉雅")
            for line in scene["lines"]
        )
        if record.get("text") != expected:
            raise ValueError(f"Story changed for {scene['id']}; regenerate narration and alignment")
        pcm = subprocess.check_output(
            [
                FFMPEG,
                "-v",
                "error",
                "-i",
                str(OUT / "deepseek-audio" / "stella" / f"{scene['id']}.wav"),
                "-ar",
                str(SR),
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
            ]
        )
        audio = np.frombuffer(pcm, dtype="<i2").astype(float)
        head = 0.35 if i == 0 else 0.12
        tail = 1.0 if i == len(STORY) - 1 else 0.25
        frames = math.ceil((head + len(audio) / SR + tail) * FPS)
        segment = np.zeros(frames * SR // FPS)
        offset = round(head * SR)
        segment[offset : offset + len(audio)] = audio
        parts.append(segment)
        cuts = record["cuts"]
        boundaries = [0] + [round((head + c["mid"]) * FPS) for c in cuts] + [frames]
        audible = np.where(abs(audio) > 250)[0]
        speech_starts = [head + audible[0] / SR] + [head + c["end"] for c in cuts]
        speech_ends = [head + c["start"] for c in cuts] + [head + audible[-1] / SR + 0.04]
        for j in range(3):
            start = (cursor_frames + boundaries[j]) / FPS
            end = (cursor_frames + boundaries[j + 1]) / FPS
            timeline.append(
                {
                    "i": i,
                    "j": j,
                    "name": f"{scene['id']}-{j}",
                    "start": start,
                    "end": end,
                    "speech_start": max(start, cursor_frames / FPS + speech_starts[j]),
                    "speech_end": min(end, cursor_frames / FPS + speech_ends[j]),
                    "text": scene["lines"][j],
                    "frames": boundaries[j + 1] - boundaries[j],
                    "timing_source": "DeepSeek ASR prefix match and local detected sentence pause",
                    "voice": "DeepSeek stella",
                    "playback_rate": 1.0,
                }
            )
        cursor_frames += frames
    full = np.concatenate(parts)
    # Original background pad, kept far below narration; no speed or pitch processing.
    music = np.zeros(len(full))
    chords = [[146.83, 220, 277.18], [130.81, 196, 246.94], [164.81, 246.94, 293.66], [146.83, 220, 329.63]]
    for k in range(math.ceil(len(full) / SR / 12)):
        lo = int(k * 12 * SR)
        hi = min(len(full), (k + 1) * 12 * SR)
        tt = np.arange(hi - lo) / SR
        env = np.minimum(1, tt / 2) * np.minimum(1, (len(tt) / SR - tt) / 2)
        music[lo:hi] = sum(np.sin(2 * np.pi * f * tt + p) for p, f in enumerate(chords[k % 4])) / 3 * env * 55
    full += music
    if max(abs(full)) > 31500:
        full *= 31500 / max(abs(full))
    writewav(OUT / "mix.wav", full)
    (OUT / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")

    def stamp(t):
        m = round(t * 1000)
        return f"{m // 3600000:02d}:{m // 60000 % 60:02d}:{m // 1000 % 60:02d},{m % 1000:03d}"

    srts = []
    for k, s in enumerate(timeline):
        st = "\n".join(subtitle_lines(s["text"]))
        srts.append(f"{k + 1}\n{stamp(s['speech_start'])} --> {stamp(s['speech_end'])}\n{st}\n")
    (OUT / "showcase.srt").write_text("\n".join(srts), encoding="utf-8-sig", newline="\n")
    lines = [
        "JEVStock 项目展示视频 · DeepSeek 女声版",
        "素材为项目保存的实测界面与记录。",
        "配音：DeepSeek stella（海星女声），按完整镜头合成，保留原生语速；未做加速或变调。",
        "字幕：DeepSeek ASR 校对，结合实际静音段确定句界。",
        "官方接口文档：https://api-docs.deepseek.com/zh-cn/guides/tts/",
        "",
    ]
    for i, s in enumerate(STORY):
        ts = next(x["start"] for x in timeline if x["i"] == i)
        lines += [
            f"{int(ts) // 60:02d}:{int(ts) % 60:02d}  {s['chapter']}",
            *s["lines"],
            f"依据：{'; '.join(s['sources'])}",
            "",
        ]
    (OUT / "narration.txt").write_text("\n".join(lines), encoding="utf-8-sig")
    print(
        json.dumps(
            {
                "duration": cursor_frames / FPS,
                "playback_rate": 1.0,
                "voice": "DeepSeek stella",
                "scenes": len(STORY),
                "shots": len(timeline),
            }
        ),
        flush=True,
    )
    return timeline


def subtitle_lines(s):
    f = font(37)
    if f.getlength(s) <= 1680:
        return [s]
    candidates = [i + 1 for i, c in enumerate(s[:-1]) if c in "，。；："]
    candidates = [i for i in candidates if f.getlength(s[:i]) <= 1680 and f.getlength(s[i:]) <= 1680]
    if candidates:
        split = min(candidates, key=lambda i: abs(f.getlength(s[:i]) - f.getlength(s[i:])))
        return [s[:split], s[split:]]
    return wrap(s, 37, 1680)


def caption(im, s):
    lines = subtitle_lines(s)
    if len(lines) > 2:
        raise ValueError("Subtitle too tall: " + s)
    y = 965 if len(lines) == 1 else 949
    for line in lines:
        text(im, (960, y), line, 37, WHITE, False, "ma")
        y += 49


def previews(timeline):
    dest = OUT / "previews"
    dest.mkdir(exist_ok=True)
    for s in timeline:
        im = slide(s["i"], s["j"])
        caption(im, s["text"])
        im.save(dest / f"{s['name']}.png")
    sheet = Image.new("RGB", (1920, math.ceil(len(timeline) / 4) * 292), BG)
    for k, s in enumerate(timeline):
        im = Image.open(dest / f"{s['name']}.png")
        im.thumbnail((472, 266))
        x = k % 4 * 480
        y = k // 4 * 292
        sheet.paste(im, (x, y))
        text(sheet, (x + 6, y + 266), f"{s['name']}  {s['start']:.1f}s", 17, MUTED)
    sheet.save(OUT / "storyboard-contact.png")
    Image.open(dest / "intro-0.png").save(OUT / "cover.png")


def render(timeline):
    total = timeline[-1]["end"]
    video = OUT / VIDEO_NAME
    cmd = [
        FFMPEG,
        "-y",
        "-v",
        "warning",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-i",
        str(OUT / "mix.wav"),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "19",
        "-pix_fmt",
        "yuv420p",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-ar",
        "48000",
        "-movflags",
        "+faststart",
        "-metadata",
        "title=JEVStock 项目答辩展示",
        "-metadata",
        "comment=Archived project evidence; DeepSeek stella neural narration; original speaking speed",
        str(video),
    ]
    with open(OUT / "encode.log", "w", encoding="utf-8") as log:
        p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        prev = None
        black = Image.new("RGB", (W, H), BG)
        try:
            for s in timeline:
                frame_base = slide(s["i"], s["j"])
                transition = round(0.38 * FPS)
                for n in range(s["frames"]):
                    tt = s["start"] + n / FPS
                    if n < transition:
                        a = (n + 1) / transition
                        a = a * a * (3 - 2 * a)
                        frame = Image.blend(prev if prev else black, frame_base, a)
                    else:
                        frame = frame_base.copy()
                    # Actual video timeline, clearly separate from software task progress.
                    d = ImageDraw.Draw(frame)
                    d.rectangle((0, 1075, W, 1079), fill="#20334f")
                    d.rectangle((0, 1075, round(W * tt / total), 1079), fill=BLUE)
                    if s["speech_start"] - 0.02 <= tt <= s["speech_end"] + 0.05:
                        caption(frame, s["text"])
                    if s["i"] == 0:
                        xx = 90 + int((tt / max(1, s["end"]) * 0.65 % 1) * 740)
                        d.ellipse((xx, 887, xx + 8, 895), fill=TEAL)
                    if total - tt < 0.5:
                        frame = Image.blend(black, frame, max(0, (total - tt) / 0.5))
                    p.stdin.write(frame.tobytes())
                prev = frame_base
                print("Rendered", s["name"], f"{s['end']:.2f}/{total:.2f}", flush=True)
        finally:
            p.stdin.close()
        if p.wait() != 0:
            raise RuntimeError((OUT / "encode.log").read_text())
    sources = sorted({source for scene in STORY for source in scene["sources"]})
    manifest = {
        "video": video.name,
        "duration_seconds": total,
        "resolution": [W, H],
        "fps": FPS,
        "voice": "DeepSeek stella (neural, original speed)",
        "source_type": "archived project screenshots and actual saved results; not a new live screen recording",
        "sources": {x: hashlib.sha256((ROOT / x).read_bytes()).hexdigest() for x in sources},
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE", video, video.stat().st_size, flush=True)


def main():
    global OUT, STORY, FONT, BOLD, FFMPEG
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story", type=Path, default=ROOT / "docs/demo/showcase/storyboard.json")
    parser.add_argument("--workspace", type=Path, default=OUT)
    parser.add_argument("--font", type=Path)
    parser.add_argument("--bold-font", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument(
        "--preview-only", action="store_true", help="Render all 33 stills without encoding video"
    )
    args = parser.parse_args()
    if not shutil.which(args.ffmpeg):
        parser.error("FFmpeg is required on PATH (or pass --ffmpeg)")
    FFMPEG = args.ffmpeg
    OUT = args.workspace.resolve()
    if OUT == ROOT or not OUT.is_relative_to((ROOT / "runtime").resolve()):
        parser.error("Workspace must be a subdirectory of this repository's ignored runtime directory")
    OUT.mkdir(parents=True, exist_ok=True)
    STORY = json.loads(args.story.read_text(encoding="utf-8"))
    expected = {
        "intro",
        "data",
        "research",
        "evidence",
        "decision",
        "review",
        "account",
        "backtest",
        "results",
        "difference",
        "outro",
    }
    if len(STORY) != 11 or {s["id"] for s in STORY} != expected or any(len(s["lines"]) != 3 for s in STORY):
        parser.error("This renderer expects the 11 reviewed showcase scenes, with three captions each")
    FONT = find_font(args.font)
    BOLD = find_font(args.bold_font, bold=True)
    timeline = prepare_deepseek()
    previews(timeline)
    if not args.preview_only:
        render(timeline)


if __name__ == "__main__":
    main()
