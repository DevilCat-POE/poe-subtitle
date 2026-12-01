# -*- coding: utf-8 -*-
"""
流亡黯道風格的介面素材（像素繪製，需要 numpy）：石刻按鈕、面板標題列。
回傳 base64 PNG，給 tk.PhotoImage(data=...) 使用；依尺寸快取。
"""
try:
    import numpy as np
except Exception:          # pragma: no cover
    np = None
from poe_orb import png_b64

_cache = {}

# 按鈕底色（上, 下）與框線金屬色
KINDS = {
    "primary": ((112, 40, 24), (34, 9, 6), (201, 169, 107)),
    "danger": ((96, 22, 20), (30, 6, 6), (190, 92, 74)),
    "normal": ((44, 36, 26), (18, 15, 11), (124, 100, 62)),
}


def available():
    return np is not None


def _noise(h, w, seed=7):
    rng = np.random.default_rng(seed + h * 131 + w)
    n = rng.random((h // 2 + 2, w // 2 + 2)).astype(np.float32)
    n = (n + np.roll(n, 1, 0) + np.roll(n, 1, 1) + np.roll(np.roll(n, 1, 0), 1, 1)) / 4   # 柔化
    n = np.repeat(np.repeat(n, 2, 0), 2, 1)[:h, :w]
    return n - 0.5


def button(w, h, kind="primary", state="normal", s=1.0):
    """state：normal／hover／disabled。s＝縮放倍率（框線粗細跟著變）。"""
    key = ("btn", w, h, kind, state, round(s, 2))
    if key in _cache:
        return _cache[key]
    top, bot, metal = (np.array(c, np.float32) for c in KINDS.get(kind, KINDS["normal"]))
    if state == "disabled":
        top, bot, metal = np.array([26, 23, 19.]), np.array([16, 14, 11.]), np.array([52, 45, 34.])
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    t = yy / max(1, h - 1)
    col = top[None, None] * (1 - t[..., None]) + bot[None, None] * t[..., None]
    # 石頭紋理＋中間亮、兩側暗
    col *= (1 + _noise(h, w)[..., None] * 0.22)
    cxw = np.abs(xx / max(1, w - 1) - 0.5) * 2
    col *= (1.08 - 0.22 * cxw ** 2)[..., None]
    if state == "hover":
        col = col * 1.28 + 10
    # 框：外黑線、金屬倒角（上亮下暗）、內黑線
    b = max(1, int(round(1 * s)))
    m = max(2, int(round(2 * s)))
    d = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    shade = np.where((yy < h / 2), 1.25, 0.7)[..., None] * (1 + 0.15 * np.cos(xx / max(1, w) * np.pi * 2))[..., None]
    mcol = metal[None, None] * shade
    if state == "hover":
        mcol = mcol * 1.2 + 18
    ring = (d >= b) & (d < b + m)
    col = np.where((d < b)[..., None], np.array([8, 6, 4.]), col)
    col = np.where(ring[..., None], mcol, col)
    col = np.where(((d >= b + m) & (d < b + m + b))[..., None], col * 0.35, col)
    # 內側上緣的一道光
    hl = (d >= b + m + b) & (d < b + m + 2 * b) & (yy < h / 2)
    col = np.where(hl[..., None], col * 1.45 + 12, col)
    out = np.empty((h, w, 4), np.uint8)
    out[..., :3] = np.clip(col, 0, 255)
    out[..., 3] = 255
    img = png_b64(out)
    if len(_cache) > 80:
        _cache.clear()
    _cache[key] = img
    return img


def header(w, h, s=1.0):
    """面板標題列：中央較亮的皮革／青銅色漸層，下緣金線往兩端淡出。"""
    key = ("hdr", w, h, round(s, 2))
    if key in _cache:
        return _cache[key]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx = np.abs(xx / max(1, w - 1) - 0.5) * 2              # 0 中央 → 1 兩端
    ty = yy / max(1, h - 1)
    base = np.array([20, 15, 10.])
    warm = np.array([58, 40, 20.])
    k = (1 - cx ** 1.6) * (0.55 + 0.45 * np.sin(ty * np.pi))
    col = base[None, None] + (warm - base)[None, None] * k[..., None]
    col *= (1 + _noise(h, w, 3)[..., None] * 0.18)
    lw = max(1, int(round(1 * s)))
    gold = np.array([201, 169, 107.])
    fade = np.clip(1 - cx ** 2.2, 0, 1)
    line = (yy >= h - lw)
    col = np.where(line[..., None], col * (1 - fade[..., None]) + gold * fade[..., None], col)
    glow = np.exp(-((h - 1 - yy) / (3 * s)) ** 2) * fade * 0.25
    col = col + (gold - col) * glow[..., None] * (~line)[..., None]
    out = np.empty((h, w, 4), np.uint8)
    out[..., :3] = np.clip(col, 0, 255)
    out[..., 3] = 255
    img = png_b64(out)
    _cache[key] = img
    return img
