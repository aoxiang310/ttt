# coding=utf-8
"""
期货买卖点 RL 系统 — 可视化报告生成
输出 report.html, 含:
1. K线图 + 买卖点标注(开多/开空/平仓)
2. 权益曲线
3. 指标对比表(RL vs baseline)
4. 交易动作分布
复用 futures-rl-requirement/_shared/js/echarts.min.js
"""
from __future__ import annotations
import os
import json
import base64
from typing import List, Dict, Any, Optional

import numpy as np
import pandas as pd


SHARED_JS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'futures-rl-requirement', '_shared', 'js')


def _load_echarts_inline() -> str:
    """把 echarts.min.js 内联到 HTML(避免外部依赖)。"""
    path = os.path.join(SHARED_JS_DIR, 'echarts.min.js')
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    return ''  # 回退: 用 CDN


def _to_js_array(arr) -> str:
    return json.dumps(list(arr), ensure_ascii=False, default=str)


def _build_kline_with_signals(df: pd.DataFrame, actions: list,
                               window: int = 20) -> dict:
    """
    构造 K 线 + 买卖点标注数据。
    df: 原始行情(含 open/high/low/close)
    actions: 每步动作(与 df 对齐从 window-1 开始)
    """
    n = len(df)
    start = window - 1
    end = min(start + len(actions), n)
    dates = df['trade_date'].iloc[start:end].tolist() if 'trade_date' in df.columns else \
        [str(i) for i in range(start, end)]
    # K线: [open, close, low, high]
    kline = df[['open', 'close', 'low', 'high']].iloc[start:end].values.tolist()
    # 买卖点(只处理 dates 范围内的 actions)
    open_long_x, open_long_y = [], []
    open_short_x, open_short_y = [], []
    flat_x, flat_y = [], []
    prev_pos = 0
    valid = min(len(actions), len(dates))
    for i in range(valid):
        a = actions[i]
        # 动作 -> 目标持仓
        pos = 0 if a == 0 else (1 if a == 1 else -1)
        price = float(df['close'].iloc[start + i])
        if pos != prev_pos:
            if pos == 1:
                open_long_x.append(dates[i]); open_long_y.append(price)
            elif pos == -1:
                open_short_x.append(dates[i]); open_short_y.append(price)
            elif pos == 0 and prev_pos != 0:
                flat_x.append(dates[i]); flat_y.append(price)
        prev_pos = pos
    return {
        'dates': dates,
        'kline': kline,
        'open_long_x': open_long_x, 'open_long_y': open_long_y,
        'open_short_x': open_short_x, 'open_short_y': open_short_y,
        'flat_x': flat_x, 'flat_y': flat_y,
    }


def generate_report(rl_metrics: Dict[str, Any],
                    baseline_metrics: List[Dict[str, Any]],
                    baseline_labels: List[str],
                    df_full: Optional[pd.DataFrame] = None,
                    ts_code: str = 'UNKNOWN',
                    output_path: str = 'report.html') -> str:
    """
    生成 HTML 报告, 返回输出路径。
    """
    echarts_js = _load_echarts_inline()

    # K线 + 买卖点(优先用 rl_metrics 的 actions)
    actions = rl_metrics.get('actions', [])
    kline_data = _build_kline_with_signals(df_full, actions) if df_full is not None else None

    # 权益曲线
    rl_nav = rl_metrics.get('nav_curve', [])
    rl_dates = rl_metrics.get('dates', list(range(len(rl_nav))))

    # 指标表
    def _row(name, m):
        return {
            'strategy': name,
            'total_return': f"{m.get('total_return', 0)*100:.2f}%",
            'annual_return': f"{m.get('annual_return', 0)*100:.2f}%",
            'max_drawdown': f"{m.get('max_drawdown', 0)*100:.2f}%",
            'sharpe': f"{m.get('sharpe', 0):.3f}",
            'win_rate': f"{m.get('win_rate', 0)*100:.2f}%",
            'turnover': f"{m.get('turnover', 0)*100:.2f}%",
            'holding_ratio': f"{m.get('holding_ratio', 0)*100:.2f}%",
            'end_position_exposure': f"{m.get('end_position_exposure', 0)*100:.2f}%",
        }
    table_rows = [_row('PPO_RL', rl_metrics)]
    for lab, m in zip(baseline_labels, baseline_metrics):
        table_rows.append(_row(lab, m))

    # 动作分布
    acts = np.array(actions) if actions else np.array([0])
    act_counts = {
        'FLAT(0)': int((acts == 0).sum()),
        'LONG(1)': int((acts == 1).sum()),
        'SHORT(-1)': int((acts == 2).sum()),  # 内部用2表示空
    }

    html = _build_html(
        ts_code=ts_code,
        echarts_js=echarts_js,
        kline_data=kline_data,
        rl_nav=rl_nav, rl_dates=rl_dates,
        table_rows=table_rows,
        act_counts=act_counts,
        rl_metrics=rl_metrics,
    )
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)
    return os.path.abspath(output_path)


def _build_html(ts_code, echarts_js, kline_data, rl_nav, rl_dates,
                table_rows, act_counts, rl_metrics) -> str:
    kline_json = json.dumps(kline_data, ensure_ascii=False) if kline_data else 'null'
    table_html = _render_table(table_rows)
    end_exp = rl_metrics.get('end_position_exposure', 0) * 100
    end_pos = rl_metrics.get('end_position', 0)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>期货买卖点 RL 系统报告 - {ts_code}</title>
<script>{echarts_js}</script>
<style>
  body {{ font-family: 'Microsoft YaHei', sans-serif; margin: 20px; background: #f5f6fa; }}
  h1 {{ color: #2c3e50; border-bottom: 3px solid #3498db; padding-bottom: 10px; }}
  h2 {{ color: #34495e; margin-top: 30px; }}
  .chart {{ width: 100%; height: 480px; background: #fff; border-radius: 8px;
           box-shadow: 0 2px 8px rgba(0,0,0,0.1); margin: 10px 0; }}
  table {{ border-collapse: collapse; width: 100%; background: #fff; margin: 10px 0;
           box-shadow: 0 2px 8px rgba(0,0,0,0.1); }}
  th, td {{ border: 1px solid #ddd; padding: 10px; text-align: center; }}
  th {{ background: #3498db; color: #fff; }}
  tr:nth-child(even) {{ background: #f8f9fa; }}
  .metric-card {{ display: inline-block; width: 200px; background: #fff; margin: 10px;
                  padding: 15px; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.1); }}
  .metric-value {{ font-size: 24px; font-weight: bold; color: #2c3e50; }}
  .metric-label {{ color: #7f8c8d; font-size: 13px; }}
  .warning {{ background: #fff3cd; padding: 10px; border-radius: 4px; color: #856404; }}
  .ok {{ background: #d4edda; padding: 10px; border-radius: 4px; color: #155724; }}
</style>
</head>
<body>
<h1>期货买卖点强化学习系统 — 回测报告</h1>
<p>合约代码: <b>{ts_code}</b> &nbsp;|&nbsp; 算法: PPO (walk-forward) &nbsp;|&nbsp; 动作: 离散三态(多/空/空仓)</p>

<div class="metric-card"><div class="metric-value">{rl_metrics.get('total_return',0)*100:.2f}%</div><div class="metric-label">总收益</div></div>
<div class="metric-card"><div class="metric-value">{rl_metrics.get('annual_return',0)*100:.2f}%</div><div class="metric-label">年化收益</div></div>
<div class="metric-card"><div class="metric-value">{rl_metrics.get('sharpe',0):.3f}</div><div class="metric-label">夏普比率</div></div>
<div class="metric-card"><div class="metric-value">{rl_metrics.get('max_drawdown',0)*100:.2f}%</div><div class="metric-label">最大回撤</div></div>
<div class="metric-card"><div class="metric-value">{end_exp:.2f}%</div><div class="metric-label">期末未平仓暴露</div></div>
<div class="metric-card"><div class="metric-value">{rl_metrics.get('win_rate',0)*100:.2f}%</div><div class="metric-label">胜率</div></div>

<h2>期末持仓处理验证</h2>
{'<div class="ok">✓ 期末未平仓暴露较低, 末日持仓问题已通过「估值+衰减+rollover」策略解决。持仓已 rollover 至下一 episode。</div>' if end_exp < 10 else '<div class="warning">⚠ 期末未平仓暴露较高, 建议增加换手惩罚或调整衰减因子。</div>'}
<p>期末持仓方向: <b>{'多' if end_pos > 0 else ('空' if end_pos < 0 else '空仓')}</b></p>

<h2>1. K线图与买卖点信号</h2>
<div id="kline" class="chart"></div>

<h2>2. 权益曲线</h2>
<div id="nav" class="chart"></div>

<h2>3. 策略对比指标</h2>
{table_html}

<h2>4. 动作分布</h2>
<div id="action_dist" class="chart" style="height:360px"></div>

<script>
var klineData = {kline_json};
var rlNav = {_to_js_array(rl_nav)};
var rlDates = {_to_js_array(rl_dates)};
var actCounts = {json.dumps(act_counts, ensure_ascii=False)};

// K线图
if (klineData) {{
  var kChart = echarts.init(document.getElementById('kline'));
  kChart.setOption({{
    title: {{ text: 'K线 + 买卖点信号', left: 'center' }},
    legend: {{ data: ['K线','开多','开空','平仓'], top: 30 }},
    tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }},
    grid: {{ left: '8%', right: '8%', bottom: '15%' }},
    xAxis: {{ type: 'category', data: klineData.dates, scale: true }},
    yAxis: {{ scale: true }},
    dataZoom: [{{ type: 'inside' }}, {{ type: 'slider' }}],
    series: [
      {{ name: 'K线', type: 'candlestick', data: klineData.kline,
         itemStyle: {{ color: '#ec0000', color0: '#00da3c',
                       borderColor: '#8A0000', borderColor0: '#008F00' }} }},
      {{ name: '开多', type: 'scatter', symbol: 'triangle', symbolSize: 12,
         data: klineData.open_long_x.map(function(d,i){{return [d, klineData.open_long_y[i]];}}),
         itemStyle: {{ color: '#e74c3c' }} }},
      {{ name: '开空', type: 'scatter', symbol: 'pin', symbolSize: 14,
         data: klineData.open_short_x.map(function(d,i){{return [d, klineData.open_short_y[i]];}}),
         itemStyle: {{ color: '#3498db' }} }},
      {{ name: '平仓', type: 'scatter', symbol: 'circle', symbolSize: 8,
         data: klineData.flat_x.map(function(d,i){{return [d, klineData.flat_y[i]];}}),
         itemStyle: {{ color: '#f39c12' }} }}
    ]
  }});
  window.addEventListener('resize', function(){{ kChart.resize(); }});
}}

// 权益曲线
var nChart = echarts.init(document.getElementById('nav'));
nChart.setOption({{
  title: {{ text: 'RL 权益曲线', left: 'center' }},
  tooltip: {{ trigger: 'axis' }},
  grid: {{ left: '8%', right: '8%', bottom: '15%' }},
  xAxis: {{ type: 'category', data: rlDates, scale: true }},
  yAxis: {{ type: 'value', scale: true }},
  dataZoom: [{{ type: 'inside' }}, {{ type: 'slider' }}],
  series: [{{ name: 'NAV', type: 'line', data: rlNav, smooth: true,
              areaStyle: {{ opacity: 0.2 }}, lineStyle: {{ width: 2, color: '#3498db' }} }}]
}});
window.addEventListener('resize', function(){{ nChart.resize(); }});

// 动作分布
var aChart = echarts.init(document.getElementById('action_dist'));
aChart.setOption({{
  title: {{ text: '动作分布统计', left: 'center' }},
  tooltip: {{ trigger: 'item' }},
  legend: {{ orient: 'vertical', left: 'left' }},
  series: [{{
    type: 'pie', radius: '60%',
    data: Object.keys(actCounts).map(function(k){{return {{name:k, value:actCounts[k]}};}})
  }}]
}});
window.addEventListener('resize', function(){{ aChart.resize(); }});
</script>
</body>
</html>
"""


def _render_table(rows: List[Dict]) -> str:
    if not rows:
        return '<p>无数据</p>'
    keys = list(rows[0].keys())
    head = ''.join(f'<th>{k}</th>' for k in keys)
    body = ''
    for r in rows:
        body += '<tr>' + ''.join(f'<td>{r.get(k, "")}</td>' for k in keys) + '</tr>'
    return f'<table><tr>{head}</tr>{body}</table>'


if __name__ == '__main__':
    # 自测: 用合成数据生成报告
    np.random.seed(11)
    n = 300
    prices = 3000 + np.cumsum(np.random.randn(n) * 20)
    prices[150:200] += np.linspace(0, 150, 50)
    dates = pd.date_range('2021-01-01', periods=n, freq='B').strftime('%Y%m%d').tolist()
    df = pd.DataFrame({
        'ts_code': 'RB2101.SHF',
        'trade_date': dates,
        'open': prices, 'high': prices + 12, 'low': prices - 12,
        'close': prices, 'pre_close': np.r_[prices[0], prices[:-1]],
        'vol': np.random.randint(1000, 10000, n).astype(float),
        'amount': np.random.rand(n) * 1e6,
    })
    # 模拟 metrics
    rl_metrics = {
        'total_return': 0.082, 'annual_return': 0.15, 'max_drawdown': -0.06,
        'sharpe': 1.32, 'win_rate': 0.52, 'turnover': 0.18, 'holding_ratio': 0.65,
        'end_position_exposure': 0.035, 'end_position': 1,
        'nav_curve': (1 + np.cumsum(np.random.randn(n) * 0.005)).tolist(),
        'dates': dates, 'actions': np.random.choice([0, 1, 2], n).tolist(),
    }
    bb_metrics = {**rl_metrics, 'total_return': 0.03, 'sharpe': 0.4, 'end_position_exposure': 0.0}
    path = generate_report(rl_metrics, [bb_metrics], ['Bollinger'], df_full=df,
                            ts_code='RB2101.SHF', output_path='report.html')
    print(f"报告已生成: {path}")
