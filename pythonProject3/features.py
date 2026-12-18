# coding=utf-8
"""
期货买卖点 RL 系统 — 特征工程模块
职责:
1. 通过 tushare 获取期货主力/单合约日线数据
2. 计算技术指标特征: MACD / RSI / ATR / 布林带 / 均线金叉 / 距到期天数
3. 归一化与训练/验证切分
所有计算仅使用历史信息, 杜绝未来函数。
"""
import os
import re
import datetime as dt
from typing import Optional, Tuple

import numpy as np
import pandas as pd
import tushare as ts

# Token 与 main.py 保持一致, 优先读环境变量
TOKEN = os.environ.get('TUSHARE_TOKEN', '59bb55ac1fc44006df68a823aaf4f0e526f1926a00fe5c4f65546e9b')


# ---------------------------------------------------------------------------
# 数据获取
# ---------------------------------------------------------------------------
def fetch_fut_daily(ts_code: str,
                    start_date: str,
                    end_date: str,
                    token: Optional[str] = None) -> pd.DataFrame:
    """
    获取期货日线数据, 返回按交易日升序的 DataFrame。
    ts_code 示例: 'RB2101.SHF'
    start_date / end_date: 'YYYYMMDD'
    """
    tk = token or TOKEN
    pro = ts.pro_api(tk)
    df = pro.fut_daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
    if df is None or len(df) == 0:
        raise ValueError(f"tushare 未返回数据: ts_code={ts_code}, {start_date}~{end_date}")
    df = df.sort_values('trade_date').reset_index(drop=True)
    df['trade_date'] = df['trade_date'].astype(str)
    return df


def fetch_fut_basic(exchange: str = 'SHF',
                    token: Optional[str] = None) -> pd.DataFrame:
    """获取期货合约基础信息(用于查询到期日)。"""
    tk = token or TOKEN
    pro = ts.pro_api(tk)
    try:
        df = pro.fut_basic(exchange=exchange, fut_type=1)
        return df if df is not None else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


# ---------------------------------------------------------------------------
# 合约到期日解析
# ---------------------------------------------------------------------------
def parse_expire_date(ts_code: str) -> Optional[dt.datetime]:
    """
    从 ts_code 解析合约到期日。例如 RB2101.SHF -> 2021-01-15。
    期货主力合约通常为交割月第15个自然日, 以此作为近似。
    若解析失败返回 None。
    """
    m = re.match(r'^([A-Za-z]+)(\d{4})\.(SHF|CZC|DCE|CFF|INE|GFEX)$', ts_code)
    if not m:
        return None
    ym = m.group(2)
    yy, mm = int(ym[:2]), int(ym[2:4])
    year = 2000 + yy
    # 交割月第15日近似
    try:
        return dt.datetime(year, mm, 15)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 技术指标
# ---------------------------------------------------------------------------
def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def add_technical_features(df: pd.DataFrame,
                           ts_code: Optional[str] = None) -> pd.DataFrame:
    """
    在 df 上计算技术指标特征, 返回新增列的副本。
    输入 df 需含: open/high/low/close/vol
    """
    out = df.copy()
    c = out['close']

    # MACD
    ema12 = _ema(c, 12)
    ema26 = _ema(c, 26)
    out['macd_dif'] = ema12 - ema26
    out['macd_dea'] = _ema(out['macd_dif'], 9)
    out['macd_hist'] = (out['macd_dif'] - out['macd_dea']) * 2.0

    # RSI(14)
    delta = c.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / 14, adjust=False).mean()
    rs = avg_gain / (avg_loss.replace(0.0, np.nan))
    out['rsi_14'] = (100.0 - 100.0 / (1.0 + rs)).fillna(50.0)

    # ATR(14)
    h, l, pc = out['high'], out['low'], out['pre_close'] if 'pre_close' in out else c.shift(1)
    tr = pd.concat([(h - l), (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    out['atr_14'] = tr.ewm(alpha=1.0 / 14, adjust=False).mean()

    # 布林带(20, 2σ)
    ma20 = c.rolling(20).mean()
    sd20 = c.rolling(20).std(ddof=0)
    out['bb_mid'] = ma20
    out['bb_up'] = ma20 + 2.0 * sd20
    out['bb_low'] = ma20 - 2.0 * sd20
    out['bb_pos'] = (c - out['bb_low']) / (2.0 * sd20).replace(0.0, np.nan)
    out['bb_pos'] = out['bb_pos'].fillna(0.5).clip(-1.0, 2.0)

    # 均线金叉
    ma5 = c.rolling(5).mean()
    out['ma5'], out['ma20'] = ma5, ma20
    out['ma_cross'] = (ma5 - ma20) / ma20.replace(0.0, np.nan)
    out['ma_cross'] = out['ma_cross'].fillna(0.0)

    # 动量与波动
    out['ret_1'] = c.pct_change().fillna(0.0)
    out['ret_5'] = (c / c.shift(5) - 1.0).fillna(0.0)
    out['vol_ratio'] = (out['vol'] / out['vol'].rolling(20).mean().replace(0.0, np.nan)).fillna(1.0).clip(0.0, 5.0)

    # 距合约到期剩余天数(归一化, 假设最大 1 年)
    if ts_code is not None:
        expire = parse_expire_date(ts_code)
    else:
        expire = None
    if expire is not None and 'trade_date' in out.columns:
        dates = pd.to_datetime(out['trade_date'], format='%Y%m%d')
        days_to_expire = (expire - dates).dt.total_seconds() / 86400.0
        out['days_to_expire'] = days_to_expire.clip(lower=0.0)
        out['days_to_expire_norm'] = (out['days_to_expire'] / 365.0).clip(0.0, 1.0)
    else:
        out['days_to_expire'] = 365.0
        out['days_to_expire_norm'] = 1.0

    out = out.replace([np.inf, -np.inf], np.nan)
    out = out.ffill().fillna(0.0)
    return out


# ---------------------------------------------------------------------------
# 归一化与切分
# ---------------------------------------------------------------------------
FEATURE_COLS = [
    'macd_dif', 'macd_dea', 'macd_hist',
    'rsi_14', 'atr_14',
    'bb_pos', 'ma_cross',
    'ret_1', 'ret_5', 'vol_ratio',
    'days_to_expire_norm',
]


def normalize_features(df: pd.DataFrame,
                       feature_cols=None) -> Tuple[pd.DataFrame, dict]:
    """
    对特征列做 min-max 归一化到 [-1, 1], 返回 (新df, scaler 信息)。
    scaler 信息可应用到测试集。
    """
    cols = feature_cols or FEATURE_COLS
    out = df.copy()
    stats = {}
    for col in cols:
        s = out[col]
        lo, hi = s.min(), s.max()
        stats[col] = (float(lo), float(hi))
        rng = hi - lo
        if rng < 1e-9:
            out[col + '_n'] = 0.0
        else:
            out[col + '_n'] = ((s - lo) / rng) * 2.0 - 1.0
    return out, stats


def apply_normalizer(df: pd.DataFrame, stats: dict,
                     feature_cols=None) -> pd.DataFrame:
    """把训练集得到的归一化统计应用到新数据。"""
    cols = feature_cols or FEATURE_COLS
    out = df.copy()
    for col in cols:
        lo, hi = stats.get(col, (0.0, 1.0))
        rng = hi - lo
        if rng < 1e-9:
            out[col + '_n'] = 0.0
        else:
            out[col + '_n'] = ((out[col] - lo) / rng) * 2.0 - 1.0
    return out


def normalized_feature_matrix(df: pd.DataFrame,
                              feature_cols=None) -> np.ndarray:
    """取出归一化后的特征矩阵。"""
    cols = feature_cols or FEATURE_COLS
    return df[[c + '_n' for c in cols]].values.astype(np.float32)


def split_train_val(df: pd.DataFrame, train_ratio: float = 0.7):
    """按时间顺序切分训练集/验证集。"""
    n = len(df)
    k = int(n * train_ratio)
    return df.iloc[:k].reset_index(drop=True), df.iloc[k:].reset_index(drop=True)
