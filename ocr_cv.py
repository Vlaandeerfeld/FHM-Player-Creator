"""
ocr_cv.py
=========
Offline OCR (RapidOCR on CPU ONNX) + OpenCV multi-scale template matching
helpers for FHM 11 UI detection. Zero dependency on PyTorch or EasyOCR.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from typing import List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np
import pyautogui
from rapidfuzz import fuzz

logger = logging.getLogger("ocr_cv")

_OCR_LOCK = threading.RLock()
_RAPID_OCR = None

Region = Tuple[int, int, int, int]  # (x, y, w, h)
OCRBox = Tuple[List[List[float]], str, float]


def ensure_desktop_attached() -> None:
    """Attach current thread to interactive input desktop on Windows."""
    try:
        if os.name == "nt":
            u = ctypes.windll.user32
            h_input = u.OpenInputDesktop(0, False, 0x01FF)
            if h_input:
                u.SetThreadDesktop(h_input)
    except Exception:
        pass


def get_ocr_engine():
    """Lazy-initialized offline RapidOCR singleton."""
    global _RAPID_OCR
    if _RAPID_OCR is None:
        with _OCR_LOCK:
            if _RAPID_OCR is None:
                from rapidocr_onnxruntime import RapidOCR

                _RAPID_OCR = RapidOCR()
                logger.info("RapidOCR (offline ONNX) initialized.")
    return _RAPID_OCR


def capture_region_bgr(region: Optional[Region] = None) -> Tuple[np.ndarray, int, int]:
    """Capture a screen region (or full screen) and return `(bgr_img, offset_x, offset_y)`."""
    ensure_desktop_attached()
    if region:
        rx, ry, rw, rh = (int(region[0]), int(region[1]), int(region[2]), int(region[3]))
        shot = pyautogui.screenshot(region=(rx, ry, rw, rh))
        offset_x, offset_y = rx, ry
    else:
        shot = pyautogui.screenshot()
        offset_x, offset_y = 0, 0
    bgr = cv2.cvtColor(np.array(shot), cv2.COLOR_RGB2BGR)
    return bgr, offset_x, offset_y


def crop_bgr(bgr_img: np.ndarray, region: Optional[Region]) -> Tuple[np.ndarray, int, int]:
    """Crop a BGR numpy image to `(x, y, w, h)` safely."""
    if not region:
        return bgr_img, 0, 0
    h, w = bgr_img.shape[:2]
    x1 = max(0, min(int(region[0]), w - 1))
    y1 = max(0, min(int(region[1]), h - 1))
    x2 = max(x1 + 1, min(int(region[0] + region[2]), w))
    y2 = max(y1 + 1, min(int(region[1] + region[3]), h))
    return bgr_img[y1:y2, x1:x2], x1, y1


def ocr_image(bgr_img: np.ndarray, scale: float = 2.0) -> List[OCRBox]:
    """
    Run offline RapidOCR on a BGR image with bicubic upscaling for small FHM fonts.
    Returns detections with bounding boxes scaled back to input image coordinates:
    `[(box_4pts, text, score), ...]`.
    """
    if bgr_img is None or bgr_img.size == 0:
        return []
    if scale and scale != 1.0:
        work = cv2.resize(
            bgr_img,
            (max(1, int(bgr_img.shape[1] * scale)), max(1, int(bgr_img.shape[0] * scale))),
            interpolation=cv2.INTER_CUBIC,
        )
    else:
        work = bgr_img
        scale = 1.0

    with _OCR_LOCK:
        engine = get_ocr_engine()
        results, _elapsed = engine(work)

    if not results:
        return []

    out: List[OCRBox] = []
    for box, text, score in results:
        scaled_box = [[float(pt[0]) / scale, float(pt[1]) / scale] for pt in box]
        out.append((scaled_box, str(text or "").strip(), float(score or 0.0)))
    return out


def group_detections_by_line(
    detections: List[OCRBox], y_threshold: int = 12
) -> List[Tuple[int, int, int, int, str]]:
    """
    Group OCR boxes sitting on the same horizontal row and return list of
    `(x, y, w, h, text)` including both individual tokens and combined lines.
    """
    if not detections:
        return []

    entries = []
    for box, text, _score in detections:
        if not text:
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
        cy = (y1 + y2) / 2.0
        entries.append((x1, y1, x2 - x1, y2 - y1, cy, text))

    # Keep individual words first (gives tighter click targets on single items)
    candidates: List[Tuple[int, int, int, int, str]] = [
        (int(x), int(y), int(w), int(h), txt) for x, y, w, h, _cy, txt in entries
    ]

    entries.sort(key=lambda e: (e[4], e[0]))
    lines: List[List[tuple]] = []
    for ent in entries:
        placed = False
        for ln in lines:
            if abs(ent[4] - ln[0][4]) <= y_threshold:
                ln.append(ent)
                placed = True
                break
        if not placed:
            lines.append([ent])

    for ln in lines:
        if len(ln) <= 1:
            continue
        ln.sort(key=lambda e: e[0])
        x1 = min(e[0] for e in ln)
        y1 = min(e[1] for e in ln)
        x2 = max(e[0] + e[2] for e in ln)
        y2 = max(e[1] + e[3] for e in ln)
        joined = " ".join(e[5] for e in ln)
        candidates.append((int(x1), int(y1), int(x2 - x1), int(y2 - y1), joined))

    return candidates


def find_text_in_image(
    bgr_img: np.ndarray,
    target_texts: Union[str, Sequence[str]],
    region: Optional[Region] = None,
    threshold: float = 75.0,
    scale: float = 2.0,
    exact_token: bool = False,
    exclude_substrings: Optional[Sequence[str]] = None,
) -> Optional[Tuple[int, int, float, str]]:
    """
    Search a BGR image (optionally cropped to `region`) for `target_texts`.
    Returns `(center_x, center_y, score, matched_text)` in full-image coords, or None.
    """
    targets = [target_texts] if isinstance(target_texts, str) else list(target_texts)
    clean_targets = [t.strip().lower() for t in targets if t and t.strip()]
    if not clean_targets:
        return None

    crop, off_x, off_y = crop_bgr(bgr_img, region)
    detections = ocr_image(crop, scale=scale)
    if not detections:
        return None

    candidates = group_detections_by_line(detections)
    excludes = [e.lower() for e in (exclude_substrings or [])]

    best: Optional[Tuple[int, int, float, str]] = None
    best_score = 0.0
    for x, y, w, h, text in candidates:
        low = text.strip().lower()
        if not low:
            continue
        if any(ex in low for ex in excludes):
            continue

        for target in clean_targets:
            if exact_token:
                score = fuzz.ratio(target, low)
            else:
                score = max(
                    fuzz.ratio(target, low),
                    fuzz.token_set_ratio(target, low) if len(target) >= 4 else 0.0,
                    fuzz.partial_ratio(target, low) if len(target) >= 5 else 0.0,
                )
            if score >= threshold and score > best_score:
                best_score = score
                cx = off_x + int(x + w / 2)
                cy = off_y + int(y + h / 2)
                best = (cx, cy, float(score), text)

    return best


def find_text_on_screen(
    target_texts: Union[str, Sequence[str]],
    region: Optional[Region] = None,
    threshold: float = 75.0,
    scale: float = 2.0,
    exact_token: bool = False,
    exclude_substrings: Optional[Sequence[str]] = None,
) -> Optional[Tuple[int, int]]:
    """Capture screen region and locate `target_texts` via RapidOCR."""
    bgr, off_x, off_y = capture_region_bgr(region)
    hit = find_text_in_image(
        bgr,
        target_texts,
        region=None,
        threshold=threshold,
        scale=scale,
        exact_token=exact_token,
        exclude_substrings=exclude_substrings,
    )
    if hit is None:
        return None
    return (off_x + hit[0], off_y + hit[1])


def read_image_text(bgr_img: np.ndarray, scale: float = 2.5) -> str:
    """Read all text from a small BGR crop joined left-to-right."""
    dets = ocr_image(bgr_img, scale=scale)
    if not dets:
        return ""
    dets.sort(key=lambda d: (min(p[1] for p in d[0]), min(p[0] for p in d[0])))
    return " ".join(d[1] for d in dets if d[1]).strip()


def read_region_text(region: Region, scale: float = 2.5) -> str:
    """Capture a screen region and return OCR'd text."""
    bgr, _, _ = capture_region_bgr(region)
    return read_image_text(bgr, scale=scale)


def _read_image_unicode(path: str, flags: int = cv2.IMREAD_COLOR) -> Optional[np.ndarray]:
    if not path or not os.path.isfile(path):
        return None
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, flags)


def find_template_in_image(
    bgr_img: np.ndarray,
    template_path: str,
    region: Optional[Region] = None,
    confidence: float = 0.78,
    grayscale: bool = True,
    scales: Sequence[float] = (1.0, 0.94, 1.06),
) -> Optional[Tuple[int, int, float]]:
    """
    Match `template_path` inside `bgr_img` using OpenCV normalized cross-correlation.
    Returns `(center_x, center_y, match_score)` in full-image coords, or None.
    """
    tpl = _read_image_unicode(template_path, cv2.IMREAD_COLOR)
    if tpl is None:
        return None

    crop, off_x, off_y = crop_bgr(bgr_img, region)
    hay_work = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if grayscale else crop
    tpl_work = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY) if grayscale else tpl

    best_score = -1.0
    best_center: Optional[Tuple[int, int]] = None

    for s in scales:
        if s == 1.0:
            tw, th = tpl_work.shape[1], tpl_work.shape[0]
            t_scaled = tpl_work
        else:
            tw = max(4, int(round(tpl_work.shape[1] * s)))
            th = max(4, int(round(tpl_work.shape[0] * s)))
            t_scaled = cv2.resize(tpl_work, (tw, th), interpolation=cv2.INTER_CUBIC)

        if th > hay_work.shape[0] or tw > hay_work.shape[1]:
            continue

        res = cv2.matchTemplate(hay_work, t_scaled, cv2.TM_CCOEFF_NORMED)
        _min_v, max_v, _min_l, max_l = cv2.minMaxLoc(res)
        if max_v > best_score:
            best_score = float(max_v)
            best_center = (off_x + max_l[0] + tw // 2, off_y + max_l[1] + th // 2)

    if best_center is not None and best_score >= confidence:
        return (best_center[0], best_center[1], best_score)
    return None


def find_template_on_screen(
    template_path: str,
    region: Optional[Region] = None,
    confidence: float = 0.78,
    grayscale: bool = True,
    scales: Sequence[float] = (1.0, 0.94, 1.06),
) -> Optional[Tuple[int, int]]:
    """Capture screen region and locate `template_path` via OpenCV."""
    bgr, off_x, off_y = capture_region_bgr(region)
    hit = find_template_in_image(
        bgr,
        template_path,
        region=None,
        confidence=confidence,
        grayscale=grayscale,
        scales=scales,
    )
    if hit is None:
        return None
    return (off_x + hit[0], off_y + hit[1])


def locate_with_fallback(
    target_texts: Union[str, Sequence[str]],
    template_path: Optional[str] = None,
    region: Optional[Region] = None,
    threshold: float = 75.0,
    template_confidence: float = 0.76,
    prefer_template: bool = False,
    exact_token: bool = False,
    exclude_substrings: Optional[Sequence[str]] = None,
    scale: float = 2.0,
) -> Optional[Tuple[int, int]]:
    """
    Locate a UI target using both RapidOCR and OpenCV template matching.
    Captures the screen region once for speed and consistency.
    """
    bgr, off_x, off_y = capture_region_bgr(region)

    def _try_ocr():
        hit = find_text_in_image(
            bgr,
            target_texts,
            region=None,
            threshold=threshold,
            scale=scale,
            exact_token=exact_token,
            exclude_substrings=exclude_substrings,
        )
        return (off_x + hit[0], off_y + hit[1]) if hit else None

    def _try_tpl():
        if not template_path:
            return None
        hit = find_template_in_image(
            bgr,
            template_path,
            region=None,
            confidence=template_confidence,
        )
        return (off_x + hit[0], off_y + hit[1]) if hit else None

    if prefer_template:
        return _try_tpl() or _try_ocr()
    return _try_ocr() or _try_tpl()
