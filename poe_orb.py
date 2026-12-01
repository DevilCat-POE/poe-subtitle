# -*- coding: utf-8 -*-
"""
流亡黯道風格的魔力球（像素繪製）。
用 numpy 逐像素畫出：玻璃球體、會流動的魔力液體、液面波紋、高光反射、青銅外框。
輸出 base64 PNG（含透明度），可以直接給 tk.PhotoImage(data=...) 使用。
沒有 numpy 時 available() 會回傳 False，GUI 會改用舊的向量畫法。
"""
import base64
import struct
import zlib

try:
    import numpy as np
except Exception:          # pragma: no cover
    np = None

# 液體配色：(深處, 中間, 亮處)
PALETTES = {
    "mana": ((3, 8, 46), (20, 58, 196), (130, 178, 255)),
    "life": ((40, 2, 4), (150, 16, 16), (255, 120, 96)),
    "gold": ((52, 28, 4), (176, 112, 28), (255, 226, 150)),
}

GLASS = 0.80     # 玻璃半徑 / 整張圖半徑
_cache = {}


def available():
    return np is not None


def _smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _static(D):
    """跟時間、進度無關的部分（座標、外框、玻璃高光），依尺寸快取。"""
    if D in _cache:
        return _cache[D]
    c = (D - 1) / 2.0
    R = D / 2.0
    Rg = R * GLASS
    yy, xx = np.mgrid[0:D, 0:D].astype(np.float32)
    px = np.sqrt((xx - c) ** 2 + (yy - c) ** 2)          # 像素距離
    u, v = (xx - c) / Rg, (yy - c) / Rg
    rho = px / Rg
    nz = np.sqrt(np.clip(1 - rho * rho, 0, 1))
    th = np.arctan2(v, u)

    # ── 青銅外框（圓環倒角＋刻紋）──
    rf = (R - 1.0) / Rg
    t = np.clip((rho - 1.0) / (rf - 1.0), 0, 1)
    slope = np.cos(np.pi * t) * 1.6                    # 圓弧斷面的斜率
    ru, rv = u / np.maximum(rho, 1e-4), v / np.maximum(rho, 1e-4)
    n = np.stack([-slope * ru, -slope * rv, np.ones_like(t)])
    n /= np.linalg.norm(n, axis=0)
    L = np.array([-0.55, -0.65, 0.52], np.float32)
    L /= np.linalg.norm(L)
    dif = np.clip(np.tensordot(L, n, 1), 0, 1)
    spec = dif ** 18
    base = np.array([92, 68, 36], np.float32)
    ring = base[:, None, None] * (0.28 + 1.05 * dif) + np.array([255, 226, 160], np.float32)[:, None, None] * spec * 0.75
    # 刻紋：兩道細溝＋每 30° 一個凹槽
    groove = 1 - 0.55 * np.exp(-((t - 0.30) / 0.045) ** 2) - 0.45 * np.exp(-((t - 0.78) / 0.04) ** 2)
    notch = np.cos(th * 12)
    groove -= 0.35 * np.clip((notch - 0.93) / 0.07, 0, 1) * ((t > 0.36) & (t < 0.72))
    ring *= groove
    # 四個方位的紅寶石
    gem = np.zeros_like(t)
    for a in (np.pi / 4, 3 * np.pi / 4, -np.pi / 4, -3 * np.pi / 4):
        gx, gy = np.cos(a) * (1 + (rf - 1) * 0.52), np.sin(a) * (1 + (rf - 1) * 0.52)
        dg = np.sqrt((u - gx) ** 2 + (v - gy) ** 2) / ((rf - 1) * 0.42)
        gem = np.maximum(gem, np.clip(1 - dg, 0, 1))
    gcol = np.array([150, 20, 24], np.float32)[:, None, None] * (0.5 + 0.9 * gem) \
        + np.array([255, 210, 190], np.float32)[:, None, None] * (gem > 0.78) * 0.6
    ring = ring * (1 - _smooth(0.0, 0.25, gem)) + gcol * _smooth(0.0, 0.25, gem)
    ring = np.clip(ring, 0, 255)

    # ── 玻璃的高光與邊緣陰影 ──
    hl = np.exp(-(((u + 0.36) * np.cos(-0.6) - (v + 0.44) * np.sin(-0.6)) / 0.34) ** 2
                - (((u + 0.36) * np.sin(-0.6) + (v + 0.44) * np.cos(-0.6)) / 0.17) ** 2)
    dot = np.exp(-(((u + 0.47) / 0.07) ** 2 + ((v + 0.50) / 0.05) ** 2))
    rimlight = np.clip((rho - 0.80) / 0.2, 0, 1) * np.clip(np.cos(th - 0.95), 0, 1) ** 3 * (rho < 1)
    edge = 1 - 0.62 * _smooth(0.70, 1.0, rho)

    alpha = np.clip(R - 0.5 - px + 0.5, 0, 1)            # 外緣反鋸齒
    inner = np.clip((Rg - px) + 0.5, 0, 1)               # 玻璃／外框交界
    s = dict(u=u, v=v, rho=rho, nz=nz, th=th, ring=ring, hl=hl, dot=dot, rim=rimlight, edge=edge,
             alpha=alpha, inner=inner, Rg=Rg)
    if len(_cache) > 6:
        _cache.clear()
    _cache[D] = s
    return s


def render(D, frac, palette="mana", phase=0.0):
    """回傳 D×D 的 RGBA uint8 陣列。frac＝液面高度 0~1，phase＝動畫時間。"""
    S = _static(D)
    u, v, rho, nz, th = S["u"], S["v"], S["rho"], S["nz"], S["th"]
    deep, mid, hi = (np.array(c, np.float32)[:, None, None] for c in PALETTES.get(palette, PALETTES["mana"]))
    frac = float(min(1.0, max(0.0, frac)))

    # 液面（兩層波浪）
    calm = 0.0 if frac >= 0.995 else 1.0
    surf = 1 - 2 * frac + calm * (0.040 * np.sin(u * 3.1 + phase * 1.15) + 0.018 * np.sin(u * 7.3 - phase * 1.9))
    surf = surf[0:1, :] if surf.ndim == 2 else surf
    below = v - surf                                     # >0 表示在液體裡
    liquid = np.clip(below * S["Rg"] + 0.5, 0, 1) * (frac > 0.002)

    # 魔力的流動紋路：極座標扭轉＋幾層移動的正弦，做出煙霧感
    sw = th + 1.6 * rho - phase * 0.35
    n1 = np.sin(sw * 3 + np.sin(rho * 6 - phase * 0.7) * 1.3) * _smooth(0.0, 0.55, rho)
    n2 = np.sin((u * 4.1 + v * 2.3) + phase * 0.9 + np.sin(v * 5.0 + phase * 0.6))
    n3 = np.sin((u * -2.7 + v * 5.3) - phase * 0.55 + n1 * 0.8)
    n4 = np.sin(u * 9.0 + n2 * 1.4 + phase * 1.3) * np.sin(v * 8.0 - n3 * 1.2 - phase * 0.8)
    noise = (n1 * 0.34 + n2 * 0.28 + n3 * 0.22 + n4 * 0.16) * 0.5 + 0.5          # 0~1
    lum = (0.30 + 0.70 * nz ** 0.7)
    k = np.clip(noise * 0.75 + 0.15, 0, 1) * lum
    col = deep * (1 - k) + mid * k
    wisp = np.clip((noise - 0.72) / 0.28, 0, 1) ** 2 * lum
    col = col + (hi - col) * wisp * 0.55
    # 液面下方的亮帶與液面亮線
    glow = np.exp(-np.clip(below, 0, None) / 0.10) * calm
    col = col + (hi - col) * glow * 0.45
    line = np.exp(-(below / 0.022) ** 2) * calm * (frac > 0.002) * (frac < 0.995)
    # 空的部分：深色玻璃，帶一點液體顏色的反光
    empty = np.array([5, 5, 9], np.float32)[:, None, None] + mid * 0.06 * nz + deep * 0.22
    glass = empty * (1 - liquid) + col * liquid
    glass = glass + (hi - glass) * line[None] * 0.85
    glass = glass * S["edge"]
    glass = glass + (np.array([255, 255, 255], np.float32)[:, None, None] - glass) * (S["hl"] * 0.42 + S["dot"] * 0.85)
    glass = glass + hi * S["rim"] * 0.35

    rgb = glass * S["inner"] + S["ring"] * (1 - S["inner"])
    out = np.empty((D, D, 4), np.uint8)
    out[..., :3] = np.clip(rgb, 0, 255).transpose(1, 2, 0)
    out[..., 3] = (S["alpha"] * 255).astype(np.uint8)
    return out


def png_b64(rgba):
    """RGBA 陣列 → base64 PNG 字串（不需要 Pillow）。"""
    h, w = rgba.shape[:2]
    raw = np.zeros((h, w * 4 + 1), np.uint8)
    raw[:, 1:] = rgba.reshape(h, w * 4)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(raw.tobytes(), 1)) + chunk(b"IEND", b"")
    return base64.b64encode(png).decode("ascii")


def orb_b64(D, frac, palette="mana", phase=0.0):
    return png_b64(render(int(D), frac, palette, phase))


if __name__ == "__main__":          # 開發用：輸出預覽圖
    import time
    t = time.time()
    for i in range(10):
        orb_b64(260, 0.6, "mana", i * 0.2)
    print("每張", round((time.time() - t) / 10 * 1000, 1), "ms")
