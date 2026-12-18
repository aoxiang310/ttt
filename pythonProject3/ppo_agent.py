# coding=utf-8
"""
期货买卖点 RL 系统 — PPO 训练脚本
- 使用 stable-baselines3 的 PPO 在 FuturesEnv 上训练
- 实现 walk-forward 滚动训练: 训练窗口 -> 验证窗口 -> 滚动, 持仓跨窗口连续(rollover)
- 提供加载/保存模型、单 episode 评估接口
"""
from __future__ import annotations
import os
import json
from typing import Callable, Optional, Tuple, List, Dict, Any

import numpy as np
import pandas as pd

from features import add_technical_features, normalize_features, apply_normalizer
from futures_env import FuturesEnv, ACT_FLAT, ACT_LONG, ACT_SHORT


def make_env(df: pd.DataFrame, **env_kwargs) -> FuturesEnv:
    """构造环境的工厂函数(SB3 需要 callable)。"""
    def _f():
        return FuturesEnv(df, **env_kwargs)
    return _f


# ---------------------------------------------------------------------------
# PPO 训练
# ---------------------------------------------------------------------------
def train_ppo(train_df: pd.DataFrame,
              total_timesteps: int = 20_000,
              n_envs: int = 1,
              seed: int = 42,
              policy_kwargs: Optional[dict] = None,
              env_kwargs: Optional[dict] = None,
              model_path: Optional[str] = None,
              verbose: int = 0):
    """
    用 SB3 PPO 训练并返回模型。
    若 model_path 提供且存在, 则加载后继续训练。
    """
    from stable_baselines3 import PPO
    from stable_baselines3.common.vec_env import DummyVecEnv

    env_kwargs = env_kwargs or {}
    vec_env = DummyVecEnv([make_env(train_df, **env_kwargs) for _ in range(n_envs)])

    policy_kwargs = policy_kwargs or dict(net_arch=[64, 64])
    model = PPO('MlpPolicy', vec_env, verbose=verbose, seed=seed,
                policy_kwargs=policy_kwargs, n_steps=1024, batch_size=64,
                learning_rate=3e-4, gamma=0.99, ent_coef=0.01)

    if model_path and os.path.exists(model_path + '.zip'):
        try:
            model = PPO.load(model_path, env=vec_env)
            print(f"[ppo] 已加载模型 {model_path}.zip, 继续训练")
        except Exception as e:
            print(f"[ppo] 加载模型失败, 重新训练: {e}")

    model.learn(total_timesteps=total_timesteps, progress_bar=False)
    if model_path:
        model.save(model_path)
        print(f"[ppo] 模型已保存到 {model_path}.zip")
    return model


def evaluate_policy_fn(model, df: pd.DataFrame,
                       rollover_position: int = 0,
                       rollover_entry: Optional[float] = None,
                       env_kwargs: Optional[dict] = None) -> Dict[str, Any]:
    """用训练好的模型在 df 上跑一个 episode, 返回统计与交易日志。"""
    env_kwargs = dict(env_kwargs or {})
    # 避免与显式参数冲突
    env_kwargs.pop('rollover_position', None)
    env_kwargs.pop('rollover_entry', None)
    env = FuturesEnv(df, rollover_position=rollover_position,
                     rollover_entry=rollover_entry, **env_kwargs)
    obs, _ = env.reset()
    done = trunc = False
    while not (done or trunc):
        action, _ = model.predict(obs, deterministic=True)
        obs, r, done, trunc, info = env.step(int(action))
    summary = env._summary()
    summary['rollover_position'] = env.position
    summary['rollover_entry'] = env.entry_price
    summary['df'] = df
    summary['env'] = env
    return summary


# ---------------------------------------------------------------------------
# Walk-forward 滚动训练
# ---------------------------------------------------------------------------
def walk_forward_train(df_full: pd.DataFrame,
                       n_windows: int = 3,
                       train_ratio_in_window: float = 0.7,
                       timesteps_per_window: int = 15_000,
                       env_kwargs: Optional[dict] = None,
                       model_path: Optional[str] = None,
                       seed: int = 42,
                       verbose: int = 0) -> Tuple[List[Dict], Any]:
    """
    Walk-forward 训练:
    - 把 df_full 切成 n_windows 个滚动窗口
    - 每个窗口前 70% 训练, 后 30% 验证
    - 验证段的期末持仓 rollover 到下一窗口训练的初始持仓
    返回 (每个验证段的评估结果列表, 最终模型)
    """
    env_kwargs = env_kwargs or {}
    n = len(df_full)
    window_size = n // n_windows
    results = []
    rollover_pos = 0
    rollover_entry = None
    last_model = None

    for i in range(n_windows):
        start = i * window_size
        end = (i + 1) * window_size if i < n_windows - 1 else n
        segment = df_full.iloc[start:end].reset_index(drop=True)
        if len(segment) < 80:
            print(f"[wf] 窗口{i} 数据过短({len(segment)}), 跳过")
            continue
        k = int(len(segment) * train_ratio_in_window)
        train_seg = segment.iloc[:k].reset_index(drop=True)
        val_seg = segment.iloc[k:].reset_index(drop=True)
        if len(val_seg) < 20:
            val_seg = train_seg.tail(40).reset_index(drop=True)

        # 用 train 段统计做归一化
        train_feat = add_technical_features(train_seg)
        _, stats = normalize_features(train_feat)
        train_norm = train_feat  # 已含 _n 列

        # 训练时 env 用 train_norm, 把 rollover 传入
        train_env_kwargs = dict(env_kwargs)
        train_env_kwargs['rollover_position'] = rollover_pos
        train_env_kwargs['rollover_entry'] = rollover_entry

        print(f"[wf] 窗口{i}/{n_windows}: train={len(train_seg)} val={len(val_seg)} "
              f"rollover_pos={rollover_pos}")
        model = train_ppo(train_norm,
                          total_timesteps=timesteps_per_window,
                          seed=seed + i, env_kwargs=train_env_kwargs,
                          model_path=None, verbose=verbose)
        last_model = model

        # 验证段: 用同样的归一化统计
        val_feat = add_technical_features(val_seg)
        val_norm = apply_normalizer(val_feat, stats)

        eval_kwargs = dict(env_kwargs)
        eval_kwargs['rollover_position'] = rollover_pos
        eval_kwargs['rollover_entry'] = rollover_entry
        res = evaluate_policy_fn(model, val_norm, env_kwargs=eval_kwargs)
        res['window'] = i
        res['train_size'] = len(train_seg)
        res['val_size'] = len(val_seg)
        res['val_start_date'] = val_seg['trade_date'].iloc[0] if 'trade_date' in val_seg.columns else str(start)
        results.append(res)
        rollover_pos = res.get('rollover_position', 0)
        rollover_entry = res.get('rollover_entry')
        print(f"[wf]   -> val_ret={res['total_return']:.4f} "
              f"sharpe={res['sharpe']:.3f} maxdd={res['max_drawdown']:.4f} "
              f"end_exp={res['end_position_exposure']:.4f} "
              f"rollover_pos={rollover_pos}")

    return results, last_model


if __name__ == '__main__':
    # 自测: 用合成数据快速跑通 walk-forward
    np.random.seed(1)
    n = 400
    prices = 3000 + np.cumsum(np.random.randn(n) * 25)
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

    print("=== Walk-forward PPO 训练(合成数据自测) ===")
    results, model = walk_forward_train(
        df, n_windows=3, timesteps_per_window=4000,
        env_kwargs=dict(max_steps=80, decay=0.95), verbose=0
    )
    print("\n=== 汇总 ===")
    for r in results:
        print(f"窗口{r['window']}: ret={r['total_return']:.4f} sharpe={r['sharpe']:.3f} "
              f"maxdd={r['max_drawdown']:.4f} end_exp={r['end_position_exposure']:.4f}")
