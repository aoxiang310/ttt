# coding=utf-8
"""
期货买卖点 RL 系统 — 端到端入口
流程:
1. 从 tushare 获取真实期货主力合约日线数据
2. 特征工程 + 归一化
3. Walk-forward PPO 训练(持仓跨窗口 rollover)
4. 规则 baseline 回测
5. 生成 report.html 可视化报告

用法:
    python run_pipeline.py                      # 默认 RB主力合约
    python run_pipeline.py --ts_code RB2101.SHF --start 20201020 --end 20210315
"""
import os
import argparse
import time

import numpy as np
import pandas as pd

import features as F
from futures_env import FuturesEnv, ACT_FLAT, ACT_LONG, ACT_SHORT
from baseline import bollinger_policy, ma_cross_policy
from ppo_agent import walk_forward_train
from backtest import aggregate_walk_forward, backtest_baseline, compare_metrics
from report import generate_report


def load_data(ts_code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """获取期货日线数据。"""
    print(f"[pipeline] 获取数据: {ts_code} {start_date}~{end_date}")
    df = F.fetch_fut_daily(ts_code, start_date, end_date)
    print(f"[pipeline] 获取到 {len(df)} 条日线数据")
    # tushare fut_daily 字段: ts_code,trade_date,pre_close,open,high,low,close,vol,amount,oi,oi_chg
    # 重命名 vol -> vol(保持),确保有 pre_close
    if 'pre_close' not in df.columns:
        df['pre_close'] = df['close'].shift(1).fillna(df['open'])
    df = df.dropna(subset=['open', 'high', 'low', 'close']).reset_index(drop=True)
    return df


def build_features(df: pd.DataFrame, ts_code: str):
    """特征工程 + 归一化, 返回 (df_full, stats)。"""
    print("[pipeline] 计算技术指标特征...")
    df_feat = F.add_technical_features(df, ts_code=ts_code)
    df_norm, stats = F.normalize_features(df_feat)
    print(f"[pipeline] 特征数: {len(F.FEATURE_COLS)}, 数据长度: {len(df_norm)}")
    return df_norm, stats


def run(ts_code: str, start_date: str, end_date: str,
        n_windows: int = 3, timesteps: int = 12_000,
        output: str = 'report.html'):
    t0 = time.time()
    # 1. 数据
    df = load_data(ts_code, start_date, end_date)
    if len(df) < 100:
        raise ValueError(f"数据量过少({len(df)}), 至少需要 100 条")

    # 2. 特征
    df_full, stats = build_features(df, ts_code)

    # 3. Walk-forward PPO 训练
    print(f"\n[pipeline] === Walk-forward PPO 训练 ({n_windows} 窗口, 每窗 {timesteps} 步) ===")
    wf_results, model = walk_forward_train(
        df_full, n_windows=n_windows, timesteps_per_window=timesteps,
        env_kwargs=dict(max_steps=max(20, len(df_full) // n_windows - 10),
                        decay=0.95, cost_rate=0.0003, slippage=1.0,
                        multiplier=10.0, leverage=10.0),
        verbose=0
    )

    # 4. RL 整体回测
    print("\n[pipeline] === RL 回测汇总 ===")
    rl_metrics = aggregate_walk_forward(wf_results)
    print(f"  总收益: {rl_metrics['total_return']*100:.2f}%  年化: {rl_metrics['annual_return']*100:.2f}%")
    print(f"  夏普: {rl_metrics['sharpe']:.3f}  最大回撤: {rl_metrics['max_drawdown']*100:.2f}%")
    print(f"  胜率: {rl_metrics['win_rate']*100:.2f}%  换手率: {rl_metrics['turnover']*100:.2f}%")
    print(f"  持仓比: {rl_metrics['holding_ratio']*100:.2f}%  期末未平仓暴露: {rl_metrics['end_position_exposure']*100:.2f}%")
    print(f"  期末持仓: {rl_metrics['end_position']}")

    # 5. Baseline 回测
    print("\n[pipeline] === Baseline 回测 ===")
    bb = backtest_baseline(df_full, bollinger_policy,
                           env_kwargs=dict(max_steps=len(df_full) - 20, decay=0.95))
    ma = backtest_baseline(df_full, ma_cross_policy,
                           env_kwargs=dict(max_steps=len(df_full) - 20, decay=0.95))

    # 6. 对比
    print("\n[pipeline] === 策略对比 ===")
    cmp = compare_metrics(rl_metrics, [bb, ma], labels=['Bollinger', 'MA_Cross'])
    print(cmp.to_string(index=False, float_format=lambda x: f"{x:.4f}"))

    # 7. 报告
    print("\n[pipeline] === 生成报告 ===")
    path = generate_report(rl_metrics, [bb, ma], ['Bollinger', 'MA_Cross'],
                           df_full=df, ts_code=ts_code, output_path=output)
    print(f"[pipeline] 报告已生成: {path}")
    print(f"[pipeline] 总耗时: {time.time() - t0:.1f}s")
    return rl_metrics, path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='期货买卖点 RL 系统端到端运行')
    parser.add_argument('--ts_code', default='RB2101.SHF', help='期货合约代码')
    parser.add_argument('--start', default='20200901', help='开始日期 YYYYMMDD')
    parser.add_argument('--end', default='20210110', help='结束日期 YYYYMMDD')
    parser.add_argument('--n_windows', type=int, default=3, help='walk-forward 窗口数')
    parser.add_argument('--timesteps', type=int, default=12_000, help='每窗口训练步数')
    parser.add_argument('--output', default='report.html', help='报告输出路径')
    args = parser.parse_args()
    run(args.ts_code, args.start, args.end, args.n_windows, args.timesteps, args.output)
