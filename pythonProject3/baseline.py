# coding=utf-8
"""
期货买卖点 RL 系统 — 规则 baseline
用途:
1. 提供布林带 / 均线金叉两个确定性策略函数, 验证 reward 与 rollover 正确性;
2. 作为 RL 的对照基线。
所有策略函数签名: policy_fn(obs: np.ndarray, env: FuturesEnv) -> int (动作)
"""
from typing import Callable
import numpy as np

from futures_env import FuturesEnv, ACT_FLAT, ACT_LONG, ACT_SHORT


def bollinger_policy(obs: np.ndarray, env: FuturesEnv,
                     lower_col: str = 'bb_low',
                     upper_col: str = 'bb_up') -> int:
    """
    布林带策略:
    - 收盘价 <= 下轨 -> 做多
    - 收盘价 >= 上轨 -> 做空
    - 其他情况保持当前持仓(惯性)
    """
    t = env.t
    if t >= len(env.df):
        return ACT_FLAT
    row = env.df.iloc[t]
    price = row['close']
    if price <= row[lower_col]:
        return ACT_LONG
    if price >= row[upper_col]:
        return ACT_SHORT
    # 跌破中轨且持多 -> 平仓
    if env.position > 0 and price < row['bb_mid']:
        return ACT_FLAT
    if env.position < 0 and price > row['bb_mid']:
        return ACT_FLAT
    # 默认维持
    return ACT_LONG if env.position > 0 else (ACT_SHORT if env.position < 0 else ACT_FLAT)


def ma_cross_policy(obs: np.ndarray, env: FuturesEnv) -> int:
    """
    均线金叉策略:
    - ma5 上穿 ma20 -> 做多
    - ma5 下穿 ma20 -> 做空
    """
    t = env.t
    if t < 1 or t >= len(env.df):
        return ACT_FLAT
    cur = env.df.iloc[t]
    prev = env.df.iloc[t - 1]
    # 金叉
    if prev['ma5'] <= prev['ma20'] and cur['ma5'] > cur['ma20']:
        return ACT_LONG
    if prev['ma5'] >= prev['ma20'] and cur['ma5'] < cur['ma20']:
        return ACT_SHORT
    return ACT_LONG if env.position > 0 else (ACT_SHORT if env.position < 0 else ACT_FLAT)


# ---------------------------------------------------------------------------
# Rollover 验证
# ---------------------------------------------------------------------------
def test_rollover(env_factory: Callable[[], FuturesEnv],
                  policy_fn: Callable,
                  n_episodes: int = 2,
                  verbose: bool = True) -> dict:
    """
    验证期末持仓 rollover 机制:
    1. 第一 episode 跑完, 记录期末持仓与 entry_price;
    2. 用同一 env_factory 构造第二 episode, 把 rollover_position 与 rollover_entry 传入;
    3. 检查第二 episode 初始持仓是否等于上一期末持仓。
    """
    results = []
    rollover_pos = 0
    rollover_entry = None
    for ep in range(n_episodes):
        env = env_factory()
        # 用 rollover 重置
        env._init_rollover_position = rollover_pos
        env._init_rollover_entry = rollover_entry
        env.reset()
        obs, _ = env.reset()
        init_pos = env.position
        done = trunc = False
        while not (done or trunc):
            a = policy_fn(obs, env)
            obs, r, done, trunc, info = env.step(a)
        summary = env._summary()
        rollover_pos = info.get('rollover_position', 0)
        rollover_entry = info.get('rollover_entry')
        results.append({
            'episode': ep,
            'init_position': init_pos,
            'final_position': env.position,
            'rollover_position': rollover_pos,
            'rollover_entry': rollover_entry,
            'total_return': summary['total_return'],
            'end_position_exposure': summary['end_position_exposure'],
            'terminated_by': info.get('terminated_by'),
        })
        if verbose:
            print(f"[ep{ep}] init_pos={init_pos} final_pos={env.position} "
                  f"rollover_pos={rollover_pos} ret={summary['total_return']:.4f} "
                  f"end_exp={summary['end_position_exposure']:.4f} "
                  f"by={info.get('terminated_by')}")
    # 校验
    ok = True
    for i in range(1, len(results)):
        prev_final = results[i - 1]['rollover_position']
        cur_init = results[i]['init_position']
        if prev_final != cur_init:
            ok = False
            print(f"  !! Rollover 校验失败: ep{i-1} 期末持仓={prev_final} != ep{i} 初始持仓={cur_init}")
    if ok and verbose:
        print("  >> Rollover 校验通过: 期末持仓已正确带入下一 episode")
    return {'ok': ok, 'episodes': results}


if __name__ == '__main__':
    # 简单自测: 用合成数据验证 baseline 与 rollover
    import pandas as pd
    from features import add_technical_features, normalize_features

    np.random.seed(0)
    n = 300
    prices = 3000 + np.cumsum(np.random.randn(n) * 20)
    dates = pd.date_range('2021-01-01', periods=n, freq='B').strftime('%Y%m%d').tolist()
    df = pd.DataFrame({
        'ts_code': 'TEST',
        'trade_date': dates,
        'open': prices, 'high': prices + 10, 'low': prices - 10,
        'close': prices, 'pre_close': np.r_[prices[0], prices[:-1]],
        'vol': np.random.randint(1000, 10000, n).astype(float),
        'amount': np.random.rand(n) * 1e6,
    })
    df = add_technical_features(df, ts_code='RB2101.SHF')
    df, _ = normalize_features(df)

    def env_factory():
        return FuturesEnv(df, max_steps=120, decay=0.95)

    print("=== 布林带策略 ===")
    s1 = env_factory()
    s1.run_policy(lambda o, e: bollinger_policy(o, e))
    print("=== 均线金叉策略 ===")
    s2 = env_factory()
    s2.run_policy(lambda o, e: ma_cross_policy(o, e))
    print("\n=== Rollover 验证(布林带) ===")
    test_rollover(env_factory, bollinger_policy, n_episodes=2)
    print("\n=== Rollover 验证(始终做多, 强制留仓) ===")
    from futures_env import ACT_LONG
    test_rollover(env_factory, lambda o, e: ACT_LONG, n_episodes=2)
