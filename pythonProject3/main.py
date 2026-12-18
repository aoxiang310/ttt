# coding=utf-8
from flask import Flask, request  # 引入request对象
import tushare as ts

import json
import os
# 通过环境变量设置 token（get_token 会优先读取 TUSHARE_TOKEN），
# 同时尝试 set_token 写入本地文件，失败时不影响启动。
os.environ['TUSHARE_TOKEN'] = '59bb55ac1fc44006df68a823aaf4f0e526f1926a00fe5c4f65546e9b'
try:
    ts.set_token('59bb55ac1fc44006df68a823aaf4f0e526f1926a00fe5c4f65546e9b')
except Exception as _e:
    print('set_token 写入本地文件失败（已改用环境变量）:', _e)

app = Flask(__name__)




#一次性获取当前交易所有股票的行情数据
@app.route("/NewAllMarket", methods=["GET", "POST"])
def NewAllMarket():
    json111=  ts.get_today_all()
    return  json111.to_json(force_ascii=False,orient='records')

#实时分笔
@app.route("/get_realtime_quotes", methods=["GET", "POST"])
def get_realtime_quotes():
    # requset.form获取表单格式的请求参数(name=zhangsan&age=18) (类似字典的对象)
    keycode =request.args["ts_code"] # 获取表单格式的请求参数
    df= ts.get_realtime_quotes([keycode])
    list1= df[['code', 'name', 'price', 'pre_close', 'high', 'low', 'volume', 'amount','date','open']]
    # 上证指数
    #ts.get_realtime_quotes('sh')
    # 上证指数 深圳成指 沪深300指数 上证50 中小板 创业板
    # ts.get_realtime_quotes(['sh', 'sz', 'hs300', 'sz50', 'zxb', 'cyb'])
    # 或者混搭
    #list1= ts.get_realtime_quotes('000581')
    #list1 = ts.get_realtime_quotes(keycode)
    json111= list1.to_json(force_ascii=False,orient='records')

   # list1.to_csv()
    return  json111







#大盘指数行情列表
@app.route("/get_index", methods=["GET", "POST"])
def get_index():
    keyyear = request.form.get("year")
    keyquarter = request.form.get("quarter")
    df = ts.get_index()

    json111= df.to_json(force_ascii=False,orient='records')

    return  json111

#大单交易数据
@app.route("/get_sina_dd", methods=["GET", "POST"])
def get_sina_dd():
    keyyear = request.form.get("year")
    keyquarter = request.form.get("quarter")
    df = ts.get_sina_dd('600848', date='2020-07-27') #默认400手

    json111= df.to_json(force_ascii=False,orient='records')

    return  json111

#分配预案
@app.route("/profit_data", methods=["GET", "POST"])
def profit_data():
    df = ts.profit_data(top=60)
    #df.sort('shares', ascending=False)

    json111= df.to_json(force_ascii=False,orient='records')

    return  json111

#
#业绩预告
#分配预案
@app.route("/forecast_data", methods=["GET", "POST"])
def forecast_data():
    df= ts.forecast_data(2019, 2)
    #df.sort('shares', ascending=False)

    json111= df.to_json(force_ascii=False,orient='records')

    return  json111
#限售股解禁
@app.route("/xsg_data", methods=["GET", "POST"])
def xsg_data():
    df= ts.xsg_data()
    #df.sort('shares', ascending=False)

    json111= df.to_json(force_ascii=False,orient='records')

    return  json111


#基金持股
@app.route("/FundHolding", methods=["GET", "POST"])
def FundHolding():
    keyyear = request.form.get("year")
    keyquarter = request.form.get("quarter")
    list1=ts.fund_holdings(keyyear, keyquarter)

    json111= list1.to_json(force_ascii=False,orient='records')

    return  json111

#新股数据
@app.route("/NewShares", methods=["GET", "POST"])
def NewShares():
    list1=ts.new_stocks()
    json111= list1.to_json(force_ascii=False,orient='records')
    return  json111








#地域分类
@app.route("/ByArea", methods=["GET", "POST"])
def ByArea():

    list1 = ts.get_area_classified()

    json111 = list1.to_json(force_ascii=False,orient='records')

    return json111

#中小板分类
@app.route("/ByMminorEnterprises", methods=["GET", "POST"])
def ByMminorEnterprises():

    list1 = ts.get_sme_classified()

    json111 = list1.to_json(force_ascii=False,orient='records')

    return json111
#创业板分类
@app.route("/GemClassification", methods=["GET", "POST"])
def GemClassification():

    list1 = ts.get_gem_classified()

    json111 = list1.to_json(force_ascii=False,orient='records')

    # list1.to_csv()
    return json111
#风险警示板分类
@app.route("/Classified", methods=["GET", "POST"])
def Classified():

    list1 = ts.get_st_classified()

    json111 = list1.to_json(force_ascii=False,orient='records')

    # list1.to_csv()
    return json111





#股票列表
@app.route("/StockList", methods=["GET", "POST"])
def StockList():

    list1 = ts.get_stock_basics()

    json111 = list1.to_json(force_ascii=False,orient='records')

    return json111

#---------------新版本_________________________________________________________________________---------------------------------------------------------------------------
#新闻快讯
@app.route("/news", methods=["GET", "POST"])
def news():

    pro = ts.pro_api()
    # 获取深圳市场20200320各板块交易数据
    df = pro.news(src='sina', start_date='2018-11-21 09:00:00', end_date='2018-11-22 10:10:00')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#国际指数
@app.route("/index_global", methods=["GET", "POST"])
def index_global():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
   # ts_code_ = request.form.get("ts_code")
    #start_date_ = request.form.get("start_date")
    #end_date_ = request.form.get("end_date")
  #exchange_= request.form.get("exchange")
    pro = ts.pro_api()
    df = pro.index_global(start_date='20200201', end_date='20200220')
    # 获取富时中国50指数
  #  df = pro.index_global(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
@app.route("/fut_daily", methods=["GET", "POST"])
def fut_daily():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]

    pro = ts.pro_api()
    df = pro.fut_daily(ts_code=ts_code_,start_date=start_date_, end_date=end_date_)

    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#获取
@app.route("/fut_mapping", methods=["GET", "POST"])
def fut_mapping():

    start_date_ = request.args["start_date"]


    pro = ts.pro_api()
    df = pro.fut_mapping(start_date=start_date_)

    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#市场交易统计
@app.route("/daily_info", methods=["GET", "POST"])
def daily_info():
   # trade_date_ = request.form.get("trade_date")
    trade_date_ = request.args["trade_date"]
  #  exchange_= request.form.get("exchange")
    pro = ts.pro_api()
    # 获取深圳市场20200320各板块交易数据
    #df = pro.daily_info(trade_date='20200320', exchange='SZ')
    df = pro.daily_info(trade_date=trade_date_, exchange='SZ,SH')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#申万行业成分构成所属行业 --问题
@app.route("/index_member", methods=["GET", "POST"])
def index_member_code():
    #ts_code_ = request.form.get("ts_code")
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    # 获取000001.SZ所属行业
    #df = pro.index_member(ts_code=ts_code_)
    df = pro.index_member(index_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#申万行业成分构成获取黄金分类的成份股
@app.route("/index_member_all", methods=["GET", "POST"])
def index_member_all():
    pro = ts.pro_api()
    # 获取黄金分类的成份股
    df = pro.index_member()
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#申万行业分类
@app.route("/index_classify", methods=["GET", "POST"])
def index_classify():
    level_ = request.args["level"]

    pro = ts.pro_api()
    # 获取申万一级行业列表
    #df = pro.index_classify(level='L1', src='SW')
    # 获取申万二级行业列表
    #df = pro.index_classify(level='L2', src='SW')
    # 获取申万三级级行业列表

    df = pro.index_classify(level=level_, src='SW')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#大盘指数每日指标
@app.route("/index_dailybasic", methods=["GET", "POST"])
def index_dailybasic():
    trade_date_ = request.args["trade_date"]

    pro = ts.pro_api()

    df = pro.index_dailybasic(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#指数成分和权重1
@app.route("/index_weight_ate", methods=["GET", "POST"])
def index_weight_ate():
    code = request.args["code"]

    pro = ts.pro_api()
    #df = pro.index_weight(trade_date=trade_date_)


    df = pro.index_weight(index_code=code, start_date='20180901', end_date='20180930')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#指数成分和权重2
@app.route("/index_weight", methods=["GET", "POST"])
def index_weight():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.index_weight(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#指数月线行情
@app.route("/index_monthly", methods=["GET", "POST"])
def index_monthly():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.index_monthly(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111


#指数周线行情
@app.route("/index_weekly", methods=["GET", "POST"])
def index_weekly():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.index_weekly(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#指数日线行情
@app.route("/index_daily", methods=["GET", "POST"])
def index_daily():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.index_daily(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111




#指数基本信息
@app.route("/index_basic", methods=["GET", "POST"])
def index_basic():
    pro = ts.pro_api()
    df = pro.index_basic()
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111


#股东增减持
@app.route("/stk_holdertrade", methods=["GET", "POST"])
def stk_holdertrade():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.stk_holdertrade(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#股东人数
@app.route("/stk_holdernumber", methods=["GET", "POST"])
def stk_holdernumber():
    ts_code_ = request.args["ts_code"]
    #start_date_ = request.form.get("start_date")
    #end_date_ = request.form.get("end_date")

    pro = ts.pro_api()
    df = pro.stk_holdernumber(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#大宗交易
@app.route("/block_trade", methods=["GET", "POST"])
def block_trade():
    #ts_code_ = request.form.get("ts_code")
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.block_trade(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#限售股解禁
@app.route("/share_float", methods=["GET", "POST"])
def share_float():
    #ann_date_ = request.form.get("ann_date")
    ann_date_ = request.args["ann_date"]
    pro = ts.pro_api()
    df = pro.share_float(ts_code=ann_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#概念股列表
@app.route("/concept_detail", methods=["GET", "POST"])
def concept_detail():
    #ts_code_ = request.form.get("ts_code")
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.concept_detail(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#概念股分类
@app.route("/concept", methods=["GET", "POST"])
def concept():

    pro = ts.pro_api()
    df = pro.concept()
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#股票回购
@app.route("/repurchase", methods=["GET", "POST"])
def repurchase():
    #ann_date_ = request.form.get("ann_date")
    ann_date_ = request.args["ann_date"]

    pro = ts.pro_api()
    df = pro.repurchase(ann_date=ann_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#股权质押明细
@app.route("/pledge_detail", methods=["GET", "POST"])
def pledge_detail():
    #ts_code_ = request.form.get("ts_code")
    ts_code_ = request.args["ts_code"]

    pro = ts.pro_api()
    df = pro.pledge_detail(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#股权质押统计数据
@app.route("/pledge_stat", methods=["GET", "POST"])
def pledge_stat():
    #ts_code_ = request.form.get("ts_code")
    ts_code_ = request.args["ts_code"]
    end_date_ = request.args["end_date"]
    #end_date_=request.form.get("end_date")

    pro = ts.pro_api()
    df = pro.pledge_stat(ts_code=ts_code_,end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#龙虎榜每日明细
@app.route("/top_list", methods=["GET", "POST"])
def top_list():
    #trade_date_ = request.form.get("trade_date")
    #ts_code_=request.form.get("ts_code")
    trade_date_ = request.args["trade_date"]
    ts_code_ = request.args["ts_code"]

    pro = ts.pro_api()
    df = pro.top_list(trade_date=trade_date_,ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#前十大流通股东
@app.route("/top10_floatholders", methods=["GET", "POST"])
def top10_floatholders():
    ts_code_ = request.args["ts_code"]
    #start_date_=request.form.get("start_date")
    #end_date_ = request.form.get("end_date")
    pro = ts.pro_api()
    df = pro.top10_floatholders(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#前十大股东
@app.route("/top10_holders", methods=["GET", "POST"])
def top10_holders():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.top10_holders(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#融资融券交易明细
@app.route("/margin_detail", methods=["GET", "POST"])
def margin_detail():
    #trade_date_ = request.form.get("trade_date")
    trade_date_ = request.args["trade_date"]
    pro = ts.pro_api()
    df = pro.margin_detail(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#融资融券交易汇总
@app.route("/margin", methods=["GET", "POST"])
def margin():
    #trade_date_ = request.form.get("trade_date")
    trade_date_ = request.args["trade_date"]
    pro = ts.pro_api()
    df = pro.margin(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#港股通十大成交股
@app.route("/ggt_top10", methods=["GET", "POST"])
def ggt_top10():
   # trade_date_ = request.form.get("trade_date")
    trade_date_ = request.args["trade_date"]
    pro = ts.pro_api()
    df = pro.ggt_top10(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#财报披露计划
@app.route("/disclosure_date", methods=["GET", "POST"])
def disclosure_date():
    #ts_code_ = request.form.get("ts_code")
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.disclosure_date(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#主营业务构成
@app.route("/fina_mainbz", methods=["GET", "POST"])
def fina_mainbz():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.fina_mainbz(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#财务审计意见
@app.route("/fina_audit", methods=["GET", "POST"])
def fina_audit():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.fina_audit(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#财务指标数据
@app.route("/fina_indicator", methods=["GET", "POST"])
def fina_indicator():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.fina_indicator(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#分红送股
@app.route("/dividend", methods=["GET", "POST"])
def dividend():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.dividend(ts_code=ts_code_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#业绩快报
@app.route("/express", methods=["GET", "POST"])
def express():
    period_ = request.args["period"]

    pro = ts.pro_api()
    df = pro.express(period=period_)
   # pro.forecast(ann_date='20190131', fields='ts_code,ann_date,end_date,type,p_change_min,p_change_max,net_profit_min')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#业绩预告
@app.route("/forecast", methods=["GET", "POST"])
def forecast():
    ann_date_ = request.args["ann_date"]
    type_ = request.args["type"] #预告类型(预增/预减/扭亏/首亏/续亏/续盈/略增/略减)
    pro = ts.pro_api()
    df = pro.forecast(ann_date=ann_date_,type=type_)
    #pro.forecast(ann_date='20190131', fields='ts_code,ann_date,end_date,type,p_change_min,p_change_max,net_profit_min')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#现金流量表
@app.route("/cashflow", methods=["GET", "POST"])
def cashflow():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]

    pro = ts.pro_api()
    df = pro.cashflow(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#资产负债表
@app.route("/balancesheet", methods=["GET", "POST"])
def balancesheet():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.balancesheet(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#利润表
@app.route("/income", methods=["GET", "POST"])
def income():
    ts_code_ = request.args["ts_code"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.income(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111


#港股通每月成交统计
@app.route("/ggt_monthly", methods=["GET", "POST"])
def ggt_monthly():
    month_ = request.args["month"]    # 月度（格式YYYYMM，下同，支持多个输入）

    pro = ts.pro_api()
    df = pro.ggt_monthly(month=month_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#港股通每日成交统计
@app.route("/ggt_daily", methods=["GET", "POST"])
def ggt_daily():
    trade_date_ = request.args["trade_date"]
    pro = ts.pro_api()
    df = pro.ggt_daily(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111

#沪深港股通持股明细
@app.route("/hk_hold", methods=["GET", "POST"])
def hk_hold():
    trade_date_ = request.args["trade_date"]
    market_type_ = request.args["market_type"] #市场类型（1：沪市 3：深市）
    pro = ts.pro_api()
    df = pro.hk_hold(trade_date=trade_date_,market_type=market_type_)
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#沪深股通十大成交股
@app.route("/hsgt_top10", methods=["GET", "POST"])
def hsgt_top10():

    trade_date_ = request.args["trade_date"]  # 交易日期 （二选一）
    #market_type_ = request.args["market_type"]  #市场类型（1：沪市 3：深市）
    pro = ts.pro_api()
    df = pro.hsgt_top10(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111

#沪深港通资金流向
@app.route("/moneyflow_hsgt", methods=["GET", "POST"])
def moneyflow_hsgt():
    trade_date_ = request.args["trade_date"]
    #rade_date_ = request.form.get("trade_date")  # 交易日期 （二选一）
    pro = ts.pro_api()
    df = pro.moneyflow_hsgt(trade_date=trade_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111

#每日涨跌停统计
@app.route("/limit_list", methods=["GET", "POST"])
def limit_list():
    trade_date_ = request.args["trade_date"]
    #trade_date_ = request.form.get("trade_date")  # 交易日期 （二选一）
    pro = ts.pro_api()

    df = pro.limit_list(trade_date=trade_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111


#每日涨跌停价格
@app.route("/stk_limit", methods=["GET", "POST"])
def stk_limit():
    trade_date_ = request.args["trade_date"]
    #trade_date_ = request.form.get("trade_date")  # 交易日期 （二选一）
    pro = ts.pro_api()
    #df = pro.moneyflow(trade_date=ts_code_)
    df = pro.stk_limit(trade_date=trade_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111

#个股资金流向
@app.route("/moneyflow", methods=["GET", "POST"])
def moneyflow():
    ts_code_ = request.args["ts_code"]
    #ts_code_ = request.form.get("ts_code")  # 股票代码 （股票和时间参数至少输入一个）
    #trade_date_ = request.form.get("trade_date")  # 交易日期 （二选一）
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    #start_date_ = request.form.get("start_date")
    #end_date_ = request.form.get("end_date")

    pro = ts.pro_api()
    #df = pro.moneyflow(trade_date=ts_code_)
    df = pro.moneyflow(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111


#每日指标
@app.route("/daily_basic", methods=["GET", "POST"])
def daily_basic():
    ts_code_ = request.args["ts_code"]
    trade_date_ = request.args["trade_date"]
    #ts_code_ = request.form.get("ts_code")  # 股票代码（二选一）
    #trade_date_ = request.form.get("trade_date")  # 交易日期 （二选一）
    #start_date_ = request.form.get("start_date")
    #end_date_ = request.form.get("end_date")

    pro = ts.pro_api()
    df = df = pro.daily_basic(ts_code=ts_code_, trade_date=trade_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#每日停复牌信息
@app.route("/suspend_d", methods=["GET", "POST"])
def suspend_d():
    #ts_code_ = request.args["ts_code"]
    #ts_code_ = request.form.get("ts_code")  # 获取表单格式的请求参数
    trade_date_ = request.args["trade_date"]
    suspend_type_ = request.form.get("suspend_type")
    #start_date_ = request.args["start_date"]
    #end_date_ = request.args["end_date"]
    #trade_date_ = request.form.get("trade_date")  # 获取表单格式的请求参数
    #start_date_ = request.form.get("start_date")
    #end_date_ = request.form.get("end_date")

    pro = ts.pro_api()
    df = df = pro.suspend_d(suspend_type=suspend_type_, trade_date=trade_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#复权因子
@app.route("/adj_factor", methods=["GET", "POST"])
def adj_factor():
    ts_code_ = request.args["ts_code"]  # 获取表单格式的请求参数
    trade_date_ = request.args["trade_date"]
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]

    pro = ts.pro_api()
    df = pro.adj_factor(ts_code=ts_code_, trade_date=trade_date_, start_date=start_date_,end_date=end_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#每日停复牌信息
@app.route("/suspend", methods=["GET", "POST"])
def suspend():
    ts_code_ = request.args["ts_code"]  # 获取表单格式的请求参数
    suspend_date_ = request.args["suspend_date"]
    resume_date_ = request.args["resume_date"]
    pro = ts.pro_api()
    df = pro.suspend(ts_code=ts_code_, suspend_date=suspend_date_, resume_date=resume_date_)
    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#A股复权行情 通用行情
@app.route("/pro_bar", methods=["GET", "POST"])
def pro_bar():
    ts_code_ = request.args["ts_code"]  # 获取表单格式的请求参数
    start_date_ = request.args["start_date"]
    end_date_ = request.args["end_date"]
    asset_=request.args["asset"]#资产类别：E股票 I沪深指数 C数字货币 F期货 FD基金 O期权，默认E
    freq_= request.args["freq"]#数据频度 ：1MIN表示1分钟（1/5/15/30/60分钟） D日线 ，默认D
    ma_=request.args["ma"]#均线，支持任意周期的均价和均量，输入任意合理int数值
    # 使用 ts.pro_bar() 获取通用行情（A股复权行情等）
    df = ts.pro_bar(ts_code=ts_code_, start_date=start_date_, end_date=end_date_, asset=asset_, freq=freq_, ma=ma_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#月线行情
@app.route("/monthly", methods=["GET", "POST"])
def monthly():
    ts_code_ = request.args["ts_code"]  # 获取表单格式的请求参数
    start_date_ = request.args["start_date"] # 获取表单格式的请求参数
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.monthly(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111


#周线行情
@app.route("/weekly", methods=["GET", "POST"])
def weekly():
    ts_code_ = request.args["ts_code"]  # 获取表单格式的请求参数
    start_date_ = request.args["start_date"]  # 获取表单格式的请求参数
    end_date_ = request.args["end_date"]
    pro = ts.pro_api()
    df = pro.weekly(ts_code=ts_code_, start_date=start_date_, end_date=end_date_)

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111
#日线行情
@app.route("/daily", methods=["GET", "POST"])
def daily():
    ts_code_= request.args["ts_code"]
    #end_date_ = request.args["end_date"]
    pro = ts.pro_api()

    df = pro.daily(ts_code=ts_code_, start_date='20170101', end_date='')
    #list1 = df[['code', 'name', 'price', 'pre_close', 'high', 'low', 'volume', 'amount', 'date', 'open']]

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111

#IPO新股列表
@app.route("/new_share", methods=["GET", "POST"])
def new_share():
    keystart = request.args["start"]
    keyend = request.args["end"]
    pro = ts.pro_api()
    #df = pro.new_share(start_date='20180901', end_date='20181018')
    df = pro.new_share(start_date=keystart, end_date=keyend)

    json111 = df.to_json(force_ascii=False,orient='records')

    # list1.to_csv()
    return json111



#管理层薪酬和持股
@app.route("/stk_rewards", methods=["GET", "POST"])
def stk_rewards():
    ts_code_ = request.args["ts_code"]
    #ts_code_ = request.form.get("ts_code")  # 获取表单格式的请求参数
    pro = ts.pro_api()

    # 获取单个公司高管全部数据
    df = pro.stk_rewards(ts_code=ts_code_)

    # 获取多个公司高管全部数据
    #  df = pro.stk_rewards(ts_code='000001.SZ,600000.SH')
    # list1 = ts.get_hist_data('600848')

    json111 = df.to_json(force_ascii=False,orient='records')

    return json111

#上市公司管理层
@app.route("/stk_managers", methods=["GET", "POST"])
def stk_managers():
    # 获取多个公司高管全部数据
    #  df = pro.stk_managers(ts_code='000001.SZ,600000.SH') 多个公司
    #ts_code_ = request.form.get("ts_code")  # 获取表单格式的请求参数
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    # 获取单个公司高管全部数据
    df = pro.stk_managers(ts_code=ts_code_)

    json111 = df.to_json(force_ascii=False,orient='records')

    # list1.to_csv()
    return json111

#上市公司基本信息
@app.route("/stock_company", methods=["GET", "POST"])
def stock_company():
    ts_code_ = request.args["ts_code"]
    #ts_code_ = request.form.get("ts_code")  # 获取表单格式的请求参数
    pro = ts.pro_api()

    df = pro.stock_company(ts_code=ts_code_)


    json111 = df.to_json(force_ascii=False,orient='records')

    return json111


#沪深股通成份股
@app.route("/hs_const", methods=["GET", "POST"])
def hs_const():
    hs_type_ = request.args["hs_type"]
    #hs_type_= request.form.get("hs_type")
    pro = ts.pro_api()

    # 获取沪股通成分
   # df = pro.hs_const(hs_type='SH')

    # 获取深股通成分
    #df = pro.hs_const(hs_type='SZ')
    list1 = pro.hs_const(hs_type_)

    print(list1.to_csv())
    json111 = list1.to_json(orient='records')

    # list1.to_csv()
    return json111
#股票曾用名
@app.route("/namechange", methods=["GET", "POST"])
def namechange():

    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.namechange(ts_code=ts_code_)
    return df.to_json(force_ascii=False,orient='records')




#股票列表
@app.route("/stock_basic", methods=["GET", "POST"])
def stock_basic():

    #is_hs_ = request.form.get("is_hs")  # 是否沪深港通标的，N否 H沪股通 S深股通
    #list_status_ = request.form.get("list_status") #上市状态： L上市 D退市 P暂停上市，默认L
    #exchange_= request.form.get("list_status") #交易所 SSE上交所 SZSE深交所 HKEX港交所(未上线)
    pro = ts.pro_api()
    #list1 = pro.stock_basic(is_hs=is_hs_,exchange=exchange_, list_status=list_status_)
    data = pro.stock_basic(exchange='', list_status='L')

    json111 = data.to_json(force_ascii=False,orient='records')

    #json1112= json.dumps(json111, ensure_ascii=False)
    # list1.to_csv()
    return json111
#指数 实时
@app.route("/nowindex", methods=["GET", "POST"])
def nowindex():
#上证指数 深圳成指 沪深300指数 上证50 中小板 创业板
    df=ts.get_realtime_quotes(['sh', 'sz', 'hs300', 'sz50', 'zxb', 'cyb'])
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#指数 历史
@app.route("/get_hist_dataindex", methods=["GET", "POST"])
def get_hist_dataindex():
#上证指数 深圳成指 沪深300指数 上证50 中小板 创业板
    df=ts.get_hist_data('hs300')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111

#上市公司基本信息
@app.route("/stock_company1", methods=["GET", "POST"])
def stock_company1():
    ts_code_ = request.args["ts_code"]
    pro = ts.pro_api()
    df = pro.stock_company(ts_code=ts_code_)
    #df = pro.stock_company(ts_code='002158')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
#交易日历
@app.route("/trade_cal", methods=["GET", "POST"])
def trade_cal():
    start_date_ = request.args["start_date"]
    end_date_=request.args["end_date"]
    pro = ts.pro_api()
    df = pro.trade_cal(exchange='', start_date=start_date_, end_date=end_date_,is_open='1')
    json111 = df.to_json(force_ascii=False,orient='records')
    return json111
if __name__ == '__main__':
   # app.run( port=8099, debug=True)
   #app.run(port=5000, debug=True)
   app.run(host='0.0.0.0', port=5000, debug=True)