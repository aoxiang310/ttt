# coding=utf-8
"""
期货买卖点 RL 系统 — Gymnasium 环境
重点设计:
- 离散动作 {0=空仓, 1=多, 2=空}
- 逐日盯市收益, 显式建模交易成本/滑点/杠杆
- 期末未平仓处理(策略A): 不强制平仓, 按 当前市价估值 * 衰减因子(0.95) 计入终结回报,
  持仓 rollover 到下一 episode。
- 终止条件: 达到最大步数 / 爆仓 / ATR 止损。
所有 reward 计算仅使用当前步及历史信息, 无未来函数。
"""
from typing import Optional, Tuple, Dict, Any

import numpy as np
import gymnasium as gym
from gymnasium import spaces

from features import normalized_feature_matrix, FEATURE_COLS


# 动作常量
ACT_FLAT = 0   # 空仓
ACT_LONG = 1   # 持多
ACT_SHORT = 2  # 持空
ACT_TO_POS = {ACT_FLAT: 0, ACT_LONG: 1, ACT_SHORT: -1}


class FuturesEnv(gym.Env):
    """
    期货交易环境。

    参数:
        df: 已经过 add_technical_features + normalize_features 处理的 DataFrame
        initial_balance: 初始资金
        cost_rate: 单边交易成本率(按成交额)
        slippage: 滑点(价格绝对值)
        multiplier: 合约乘数
        leverage: 杠杆率(用于爆仓判断)
        window: 观测窗口长度
        max_steps: 最大步数; None 则取 len(df)-window
        decay: 期末未平仓估值衰减因子
        rollover_position: 上一期末持仓(用于 rollover)
        rollover_entry: 上一期末持仓成本价
        atr_stop_mult: ATR 止损倍数; None 关闭
        punish_drawdown: 回撤惩罚系数
        punish_turnover: 换手惩罚系数
    """
    metadata = {'render.modes': ['human']}

    def __init__(self,
                 df,
                 initial_balance: float = 1_000_000.0,
                 cost_rate: float = 0.0003,
                 slippage: float = 1.0,
                 multiplier: float = 10.0,
                 leverage: float = 10.0,
                 window: int = 20,
                 max_steps: Optional[int] = None,
                 decay: float = 0.95,
                 rollover_position: int = 0,
                 rollover_entry: Optional[float] = None,
                 atr_stop_mult: Optional[float] = None,
                 punish_drawdown: float = 0.5,
                 punish_turnover: float = 0.0005):
        super().__init__()
        self.df = df.reset_index(drop=True)
        self.initial_balance = float(initial_balance)
        self.cost_rate = float(cost_rate)
        self.slippage = float(slippage)
        self.multiplier = float(multiplier)
        self.leverage = float(leverage)
        self.window = int(window)
        self.decay = float(decay)
        self.atr_stop_mult = atr_stop_mult
        self.punish_drawdown = float(punish_drawdown)
        self.punish_turnover = float(punish_turnover)

        # 特征矩阵(归一化)
        self._feat = normalized_feature_matrix(self.df, FEATURE_COLS)
        self._feat = np.nan_to_num(self._feat, nan=0.0, posinf=1.0, neginf=-1.0)

        # 行情
        self._close = self.df['close'].values.astype(np.float64)
        self._high = self.df['high'].values.astype(np.float64)
        self._low = self.df['low'].values.astype(np.float64)
        self._atr = self.df['atr_14'].values.astype(np.float64)

        n = len(self.df)
        self.max_steps = max_steps if max_steps is not None else max(1, n - self.window)

        # 动作: 0/1/2; 观测: (window, len(FEATURE_COLS) + 1) 最后一列为持仓状态
        self.action_space = spaces.Discrete(3)
        obs_dim = len(FEATURE_COLS) + 1
        self.observation_space = spaces.Box(
            low=-5.0, high=5.0, shape=(self.window, obs_dim), dtype=np.float32
        )

        # rollover 初始状态
        self._init_rollover_position = int(rollover_position)
        self._init_rollover_entry = rollover_entry
        self.reset()

    # ------------------------------------------------------------------
    def _build_obs(self, t: int) -> np.ndarray:
        """构造 t 时刻的观测(window 历史 + 持仓状态)。"""
        start = max(0, t - self.window + 1)
        feat = self._feat[start:t + 1]
        if len(feat) < self.window:
            pad = np.zeros((self.window - len(feat), feat.shape[1]), dtype=np.float32)
            feat = np.vstack([pad, feat])
        pos = np.full((self.window, 1), self.position, dtype=np.float32)
        return np.hstack([feat, pos]).astype(np.float32)

    def _exec_action(self, action: int, price: float) -> float:
        """执行动作, 返回交易成本。"""
        target = ACT_TO_POS[int(action)]
        if target == self.position:
            return 0.0
        # 换仓: 先平旧仓, 再开新仓(两次成交)
        cost = 0.0
        if self.position != 0:
            # 平仓成交价 = price ± slippage
            fill = price + (self.slippage if self.position > 0 else -self.slippage)
            cost += abs(self.position) * fill * self.multiplier * self.cost_rate
        if target != 0:
            fill = price + (-self.slippage if target > 0 else self.slippage)
            cost += abs(target) * fill * self.multiplier * self.cost_rate
            self.entry_price = fill
        else:
            self.entry_price = None
        self.position = target
        self.last_action = int(action)
        return cost

    # ------------------------------------------------------------------
    def reset(self, *, seed: Optional[int] = None,
              options: Optional[Dict[str, Any]] = None):
        super().reset(seed=seed)
        self.t = self.window - 1
        self.position = self._init_rollover_position
        self.entry_price = self._init_rollover_entry if self._init_rollover_entry else None
        self.balance = self.initial_balance
        self.equity_curve = [self.balance]
        self.nav_curve = [self.balance]
        self.trade_log = []
        self.actions_log = []
        self.peak = self.balance
        self.terminated_by = None
        self.last_action = None

        # rollover 持仓的初始市值暴露已在初始资金中体现, 不额外加 reward
        obs = self._build_obs(self.t)
        info = {'rollover_position': self.position}
        return obs, info

    def step(self, action: int):
        # 当前步信息
        t = self.t
        price_t = self._close[t]
        price_next = self._close[t + 1] if (t + 1) < len(self._close) else price_t

        # 1) 在 t 收盘前根据动作换仓(以 t 的 close 为成交价)
        cost = self._exec_action(action, price_t)

        # 2) 逐日盯市: 持仓在 t+1 收盘时的浮动盈亏(用当前可得 close_next, 不用未来)
        # 严格意义上 t 步 reward 应反映 action 执行后的次日变化, 这里用 close_next
        # 与 close_t 的差作为持仓收益(已实现到 t+1)。
        pnl = self.position * (price_next - price_t) * self.multiplier
        reward = pnl - cost

        # 换手惩罚
        if action != self.last_action and self.last_action is not None:
            reward -= self.punish_turnover * self.balance
        # 实际换仓的惩罚放在 cost 中已体现, 这里再补一个软惩罚
        if len(self.actions_log) > 0 and self.actions_log[-1] != action:
            reward -= self.punish_turnover * 0.5

        # 账户更新
        self.balance += reward
        self.equity_curve.append(self.balance)
        self.peak = max(self.peak, self.balance)
        # NAV = 余额 + 未平仓浮盈(基于当前 close_next)
        unreal = self.position * (price_next - (self.entry_price or price_t)) * self.multiplier \
            if self.position != 0 else 0.0
        nav = self.balance + unreal
        self.nav_curve.append(nav)

        # 回撤惩罚
        drawdown = (self.peak - nav) / max(self.peak, 1.0)
        reward -= self.punish_drawdown * drawdown

        # 记录
        self.actions_log.append(int(action))
        self.trade_log.append({
            't': t,
            'date': self.df['trade_date'].iloc[t] if 'trade_date' in self.df.columns else str(t),
            'action': int(action),
            'position': self.position,
            'price': price_t,
            'pnl': pnl,
            'cost': cost,
            'reward': reward,
            'balance': self.balance,
            'nav': nav,
        })

        # 终止判断
        terminated = False
        truncated = False

        # 爆仓
        if nav <= 0:
            terminated = True
            self.terminated_by = 'bankrupt'

        # ATR 止损
        if self.atr_stop_mult is not None and self.position != 0 and self.entry_price is not None:
            atr = self._atr[t] if not np.isnan(self._atr[t]) else 0.0
            stop_dist = self.atr_stop_mult * atr
            if stop_dist > 0:
                if self.position > 0 and price_next <= self.entry_price - stop_dist:
                    # 触发止损 -> 强制平仓(单独的退出动作)
                    self._exec_action(ACT_FLAT, price_next)
                    self.terminated_by = 'atr_stop'
                elif self.position < 0 and price_next >= self.entry_price + stop_dist:
                    self._exec_action(ACT_FLAT, price_next)
                    self.terminated_by = 'atr_stop'

        # 推进时间
        self.t += 1
        if self.t >= len(self.df) - 1 or (self.t - (self.window - 1)) >= self.max_steps:
            truncated = True
            # 期末未平仓处理: 估值 * decay 计入终结回报, 持仓 rollover
            if self.position != 0:
                cur_price = self._close[min(self.t, len(self.df) - 1)]
                unreal_terminal = self.position * (cur_price - (self.entry_price or cur_price)) * self.multiplier
                terminal_bonus = unreal_terminal * self.decay
                reward += terminal_bonus
                self.balance += terminal_bonus
                self.terminated_by = self.terminated_by or 'end_with_position'
            else:
                self.terminated_by = self.terminated_by or 'end_flat'

        obs = self._build_obs(min(self.t, len(self.df) - 1))
        info = {
            'pnl': pnl,
            'cost': cost,
            'balance': self.balance,
            'nav': nav,
            'position': self.position,
            'rollover_position': self.position if truncated else 0,
            'rollover_entry': self.entry_price if truncated else None,
            'terminated_by': self.terminated_by,
        }
        return obs, float(reward), bool(terminated), bool(truncated), info

    def render(self):
        last = self.trade_log[-1] if self.trade_log else {}
        print(f"[t={last.get('t', -1)} pos={last.get('position', 0)} "
              f"reward={last.get('reward', 0):.2f} nav={last.get('nav', self.balance):.2f}]")

    # ------------------------------------------------------------------
    def run_policy(self, policy_fn) -> Dict[str, Any]:
        """
        用一个确定性策略函数 policy_fn(obs, env) -> action 跑完整个 episode。
        用于规则 baseline 与回测。返回统计信息。
        """
        obs, _ = self.reset()
        done = False
        trunc = False
        while not (done or trunc):
            action = policy_fn(obs, self)
            obs, r, done, trunc, info = self.step(action)
        return self._summary()

    def _summary(self) -> Dict[str, Any]:
        nav = np.asarray(self.nav_curve, dtype=np.float64)
        if len(nav) < 2:
            return {'total_return': 0.0, 'max_drawdown': 0.0, 'sharpe': 0.0,
                    'win_rate': 0.0, 'turnover': 0.0, 'holding_ratio': 0.0,
                    'end_position_exposure': 0.0, 'equity_curve': nav.tolist(),
                    'trade_log': self.trade_log}
        rets = np.diff(nav) / np.abs(nav[:-1])
        total_ret = nav[-1] / nav[0] - 1.0
        peak = np.maximum.accumulate(nav)
        dd = (nav - peak) / peak
        max_dd = float(np.min(dd))
        std = float(np.std(rets)) if len(rets) > 1 else 1e-9
        sharpe = float(np.mean(rets) / max(std, 1e-9)) * np.sqrt(252) if std > 1e-9 else 0.0
        # 胜率: 按每步 reward
        rewards = np.array([x['reward'] for x in self.trade_log])
        win_rate = float((rewards > 0).sum() / max(len(rewards), 1))
        # 换手率: 动作变化次数 / 总步数
        acts = np.array(self.actions_log)
        changes = int(np.sum(np.abs(np.diff(acts)) > 0)) if len(acts) > 1 else 0
        turnover = changes / max(len(acts), 1)
        holding_ratio = float((acts != ACT_FLAT).sum() / max(len(acts), 1))
        # 期末未平仓暴露比例
        if self.position != 0:
            last_price = self._close[min(self.t, len(self.df) - 1)]
            exp = abs(self.position) * last_price * self.multiplier
            end_pos_exposure = float(exp / max(self.balance, 1.0))
        else:
            end_pos_exposure = 0.0
        return {
            'total_return': float(total_ret),
            'max_drawdown': float(max_dd),
            'sharpe': float(sharpe),
            'win_rate': float(win_rate),
            'turnover': float(turnover),
            'holding_ratio': float(holding_ratio),
            'end_position_exposure': float(end_pos_exposure),
            'equity_curve': nav.tolist(),
            'trade_log': self.trade_log,
            'actions_log': self.actions_log,
        }
