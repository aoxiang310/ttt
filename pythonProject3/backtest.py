# coding=utf-8
"""
期货买卖点 RL 系统 — 回测模块
职责:
1. 把 walk-forward 各验证段拼接为完整权益曲线;
2. 计算整体回测指标: 年化收益、最大回撤、Sharpe、胜率、换手率、持仓比、期末未平仓暴露;
3. 与规则 baseline 对比;
4. 输出标准化的回测结果字典供报告生成使用。
"""
from __future__ import annotations
from typing import List, Dict, Any, Optional, Callable
import math

import numpy as np
import pandas as pd

from features import add_technical_features, normalize_features, apply_normalizer
from futures_env import FuturesEnv, ACT_FLAT, ACT_LONG, ACT_SHORT
from baseline import bollinger_policy, ma_cross_policy


def aggregate_walk_forward(wf_results: List[Dict[str, Any]],
                           initial_balance: float = 1_000_000.0) -> Dict[str, Any]:
    """
    把 walk_forward_train 返回的各段评估结果拼接为整体回测。
    每段 equity_curve 是该段 NAV 序列, 需按复利衔接。
    """
    all_dates = []
    all_nav = []
    all_actions = []
    all_trade_log = []
    all_prices = []
    cumulative_factor = 1.0  # 复利累计因子

    for r in wf_results:
        env = r.get('env')
        if env is None:
            continue
        nav = np.asarray(r['equity_curve'], dtype=np.float64)
        if len(nav) < 2:
            continue
        # 归一化该段为相对收益序列(从1开始), 再乘累计因子
        rel = nav / nav[0]
        rel = rel * cumulative_factor
        all_nav.extend(rel.tolist())
        # 动作日志
        acts = r.get('actions_log', [])
        all_actions.extend(acts)
        # 交易日志
        tl = r.get('trade_log', [])
        all_trade_log.extend(tl)
        # 日期与价格
        df = r.get('df')
        if df is not None:
            t_start = env.window - 1
            t_end = min(env.t, len(df) - 1)
            seg_dates = df['trade_date'].iloc[t_start:t_end + 1].tolist() \
                if 'trade_date' in df.columns else [str(i) for i in range(t_start, t_end + 1)]
            seg_prices = df['close'].iloc[t_start:t_end + 1].tolist()
            all_dates.extend(seg_dates)
            all_prices.extend(seg_prices)
        # 累计因子更新为该段末的相对值
        cumulative_factor = rel[-1]

    nav_arr = np.asarray(all_nav, dtype=np.float64)
    return _compute_metrics(nav_arr, all_actions, all_trade_log, all_dates, all_prices,
                            wf_results, initial_balance)


def _compute_metrics(nav: np.ndarray, actions: list, trade_log: list,
                     dates: list, prices: list,
                     wf_results: list, initial_balance: float) -> Dict[str, Any]:
    if len(nav) < 2:
        return {'total_return': 0.0, 'annual_return': 0.0, 'max_drawdown': 0.0,
                'sharpe': 0.0, 'win_rate': 0.0, 'turnover': 0.0, 'holding_ratio': 0.0,
                'end_position_exposure': 0.0}
    rets = np.diff(nav) / np.abs(nav[:-1])
    total_ret = nav[-1] / nav[0] - 1.0
    n_days = len(nav)
    # 年化: 假设252个交易日, 这里 nav 是按交易日
    annual_return = (1.0 + total_ret) ** (252.0 / max(n_days - 1, 1)) - 1.0
    peak = np.maximum.accumulate(nav)
    dd = (nav - peak) / peak
    max_dd = float(np.min(dd))
    std = float(np.std(rets))
    sharpe = float(np.mean(rets) / max(std, 1e-9)) * math.sqrt(252) if std > 1e-9 else 0.0
    rewards = np.array([x['reward'] for x in trade_log]) if trade_log else np.array([0.0])
    win_rate = float((rewards > 0).sum() / max(len(rewards), 1))
    acts = np.array(actions) if actions else np.array([0])
    changes = int(np.sum(np.abs(np.diff(acts)) > 0)) if len(acts) > 1 else 0
    turnover = changes / max(len(acts), 1)
    holding_ratio = float((acts != ACT_FLAT).sum() / max(len(acts), 1))
    # 期末未平仓暴露(取最后一段)
    end_exp = float(wf_results[-1].get('end_position_exposure', 0.0)) if wf_results else 0.0
    end_pos = int(wf_results[-1].get('rollover_position', 0)) if wf_results else 0

    return {
        'total_return': float(total_ret),
        'annual_return': float(annual_return),
        'max_drawdown': float(max_dd),
        'sharpe': float(sharpe),
        'win_rate': float(win_rate),
        'turnover': float(turnover),
        'holding_ratio': float(holding_ratio),
        'end_position_exposure': float(end_exp),
        'end_position': end_pos,
        'n_steps': int(len(nav)),
        'nav_curve': nav.tolist(),
        'dates': dates,
        'prices': prices,
        'actions': actions,
        'trade_log': trade_log,
    }


# ---------------------------------------------------------------------------
# Baseline 回测
# ---------------------------------------------------------------------------
def backtest_baseline(df_full: pd.DataFrame,
                      policy_fn: Callable,
                      initial_balance: float = 1_000_000.0,
                      env_kwargs: Optional[dict] = None,
                      window: int = 20) -> Dict[str, Any]:
    """用规则策略在完整数据上跑一次回测。"""
    env_kwargs = env_kwargs or {}
    env = FuturesEnv(df_full, **env_kwargs)
    summary = env.run_policy(policy_fn)
    # 转换为统一格式
    nav = np.asarray(summary['equity_curve'], dtype=np.float64)
    acts = summary.get('actions_log', [])
    tl = summary.get('trade_log', [])
    dates = df_full['trade_date'].iloc[window - 1:window - 1 + len(nav)].tolist() \
        if 'trade_date' in df_full.columns else [str(i) for i in range(len(nav))]
    prices = df_full['close'].iloc[window - 1:window - 1 + len(nav)].tolist()
    metrics = _compute_metrics(nav, acts, tl, dates, prices,
                              [{'end_position_exposure': summary['end_position_exposure'],
                                'rollover_position': env.position}], initial_balance)
    metrics['env'] = env
    return metrics


# ---------------------------------------------------------------------------
# 对比报告
# ---------------------------------------------------------------------------
def compare_metrics(rl_metrics: Dict, baseline_metrics_list: List[Dict],
                    labels: Optional[List[str]] = None) -> pd.DataFrame:
    """生成对比表。"""
    labels = labels or [f'baseline_{i}' for i in range(len(baseline_metrics_list))]
    rows = []
    rl_row = {'strategy': 'PPO_RL'}
    for k in ['total_return', 'annual_return', 'max_drawdown', 'sharpe',
              'win_rate', 'turnover', 'holding_ratio', 'end_position_exposure']:
        rl_row[k] = rl_metrics.get(k, 0.0)
    rows.append(rl_row)
    for lab, m in zip(labels, baseline_metrics_list):
        row = {'strategy': lab}
        for k in ['total_return', 'annual_return', 'max_drawdown', 'sharpe',
                  'win_rate', 'turnover', 'holding_ratio', 'end_position_exposure']:
            row[k] = m.get(k, 0.0)
        rows.append(row)
    return pd.DataFrame(rows)


if __name__ == '__main__':
    # 自测: 用合成数据对比 RL 与 baseline
    np.random.seed(7)
    n = 500
    prices = 3000 + np.cumsum(np.random.randn(n) * 25)
    # 加入趋势段
    prices[200:350] += np.linspace(0, 200, 150)
    dates = pd.date_range('2021-01-01', periods=n, freq='B').strftime('%Y%m%d').tolist()
    df = pd.DataFrame({
        'ts_code': 'RB2101.SHF',
        'trade_date': dates,
        'open': prices, 'high': prices + 12, 'low': prices - 12,
        'close': prices, 'pre_close': np.r_[prices[0], prices[:-1]],
        'vol': np.random.randint(1000, 10000, n).astype(float),
        'amount': np.random.rand(n) * 1e6,
    })
    df = add_technical_features(df, ts_code='RB2101.SHF')
    df, _ = normalize_features(df)

    from ppo_agent import walk_forward_train
    print("=== Walk-forward 训练 ===")
    wf_results, model = walk_forward_train(
        df, n_windows=3, timesteps_per_window=4000,
        env_kwargs=dict(max_steps=100, decay=0.95), verbose=0
    )
    rl_metrics = aggregate_walk_forward(wf_results)

    print("\n=== Baseline 回测 ===")
    bb = backtest_baseline(df, bollinger_policy, env_kwargs=dict(max_steps=len(df) - 20))
    ma = backtest_baseline(df, ma_cross_policy, env_kwargs=dict(max_steps=len(df) - 20))

    print("\n=== 对比表 ===")
    cmp = compare_metrics(rl_metrics, [bb, ma], labels=['Bollinger', 'MA_Cross'])
    print(cmp.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    print("\nRL 期末未平仓暴露:", rl_metrics['end_position_exposure'])
    print("RL 期末持仓:", rl_metrics['end_position'])
