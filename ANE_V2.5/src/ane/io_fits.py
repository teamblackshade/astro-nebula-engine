"""FITS 图像读取：归一化为 8-bit BGR，供 ANE 引擎使用。

优先使用 astropy（若存在，处理压缩/复杂格式更稳健）；否则使用内置的纯 numpy
读取器（覆盖标准未压缩 IMAGE HDU，满足天文图像常见需求）。最终都会做 NaN/inf
清洗并按 1–99 百分位裁剪归一化到 [0,1]，再转 8-bit BGR。
"""
from __future__ import annotations
import numpy as np
import cv2

try:
    from astropy.io import fits as _astropy_fits
except Exception:  # ImportError 或其他
    _astropy_fits = None


def _read_fits_with_astropy(path: str) -> np.ndarray:
    with _astropy_fits.open(path) as hdul:
        data = np.asarray(hdul[0].data, dtype=np.float64)
    return data


def _read_fits_with_numpy(path: str) -> np.ndarray:
    if str(path).lower().endswith('.gz'):
        import gzip
        with gzip.open(path, 'rb') as fh:
            raw = fh.read()
    else:
        with open(path, 'rb') as fh:
            raw = fh.read()
    # ---- 解析文件头（每 2880 字节一块，含 END 结束） ----
    offset = 0
    header_bytes = b''
    while True:
        block = raw[offset:offset + 2880]
        if len(block) < 2880:
            raise RuntimeError('FITS 文件头不完整或已损坏')
        header_bytes += block
        offset += 2880
        try:
            text = block.decode('ascii')
        except Exception:
            raise RuntimeError('FITS 文件头含非 ASCII 内容，可能是压缩格式（.fz），请安装 astropy 或先解压')
        if 'END' in text:
            break
        if offset > 2880 * 200:
            raise RuntimeError('未能在 FITS 文件头中找到 END 标记')
    card_text = header_bytes.decode('ascii', errors='replace')
    hdr: dict[str, str] = {}
    for i in range(0, len(card_text), 80):
        card = card_text[i:i + 80]
        if card.startswith('END'):
            break
        if '=' not in card:
            continue
        key, _, rest = card.partition('=')
        hdr[key.strip()] = rest.split('/')[0].strip()
    bitpix = int(hdr['BITPIX'])
    naxis = int(hdr.get('NAXIS', '0'))
    if naxis == 0:
        raise RuntimeError('FITS 无图像数据（NAXIS=0）')
    dims = [int(hdr['NAXIS%d' % (k + 1)]) for k in range(naxis)]
    bscale = float(hdr.get('BSCALE', '1.0'))
    bzero = float(hdr.get('BZERO', '0.0'))
    blank = hdr.get('BLANK')
    dtype_map = {8: '>u1', 16: '>i2', 32: '>i4', 64: '>i8', -32: '>f4', -64: '>f8'}
    if bitpix not in dtype_map:
        raise RuntimeError(f'不支持的 BITPIX={bitpix}（请安装 astropy 以读取该格式）')
    n = int(np.prod(dims)) * (abs(bitpix) // 8)
    data_bytes = raw[offset:offset + n]
    if len(data_bytes) < n:
        raise RuntimeError('FITS 数据区不完整或已损坏')
    arr = np.frombuffer(data_bytes, dtype=np.dtype(dtype_map[bitpix])).astype(np.float64)
    if blank is not None and bitpix > 0:
        arr[arr == float(blank)] = np.nan
    if bscale != 1.0 or bzero != 0.0:
        arr = arr * bscale + bzero
    arr = arr.reshape(dims[::-1])
    return arr


def load_fits_to_bgr(path: str) -> np.ndarray:
    """读取 FITS 文件并返回 uint8 BGR 三通道数组。"""
    try:
        if _astropy_fits is not None:
            data = _read_fits_with_astropy(path)
        else:
            data = _read_fits_with_numpy(path)
    except Exception as exc:
        raise RuntimeError(f'无法读取 FITS 文件：{exc}')
    data = np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0)
    if data.ndim == 3 and data.shape[0] in (3, 4):
        # RGB(A) 立方：按三平面处理成彩色
        cube = data[:3]
        vmin, vmax = np.percentile(cube, (1, 99))
        span = max(vmax - vmin, 1e-9)
        norm = np.clip((cube - vmin) / span, 0.0, 1.0)
        rgb = (norm.transpose(1, 2, 0) * 255.0).astype(np.uint8)
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if data.ndim == 3:
        data = data[0]
    vmin, vmax = np.percentile(data, (1, 99))
    span = max(vmax - vmin, 1e-9)
    data = np.clip((data - vmin) / span, 0.0, 1.0)
    rgb = (data * 255.0).astype(np.uint8)
    if rgb.ndim == 2:
        rgb = cv2.cvtColor(rgb, cv2.COLOR_GRAY2BGR)
    elif rgb.ndim == 3 and rgb.shape[2] >= 3:
        rgb = cv2.cvtColor(rgb[..., :3], cv2.COLOR_RGB2BGR)
    return rgb
