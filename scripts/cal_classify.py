#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
国金门户 · 大事日历分类与口径规范化
====================================

给 us-cal-data 的每条事件补四个分类指标，并把同一类条目的写法收敛到统一口径。

三个指标（详细定义见 docs/日历分类指标.md）：

  cat     一级范畴，决定格子色条与图例，4 值：econ / pol / dip / mkt
  topic   议题域，用于检索与聚合，11 值：price / labor / growth / trade / money /
          fiscal / tech / energy / security / election / calendar
  actor   主导主体，8 值：exec / agency / congress / fed / court / stats / intl / none

为什么要有这套东西：原方案只有 econ/pol/dip/hol 四类，结果「美国对外投资安全计划
拟议规则意见期截止」这类行政规则制定被塞进 econ，「政治」只剩 12 条选举与国会程序；
同一类条目（如联邦假日）标题后缀、备注句式、来源写法各写各的，无法横向比较。

用法：
    python3 scripts/cal_classify.py check             # 体检：覆盖、取值合法性、跨类冲突
    python3 scripts/cal_classify.py report            # 打印分类结果（按范畴分组）
    python3 scripts/cal_classify.py report --csv out.csv
    python3 scripts/cal_classify.py apply             # 写入 index.html（幂等）
    python3 scripts/cal_classify.py apply --fix-holiday   # 同时统一假日标题与备注口径

退出码：check 0 合规 / 1 有问题；其余 0 完成
"""

import argparse
import collections
import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_PORTAL = os.path.join(ROOT, 'index.html')
BLOCK_RE = re.compile(
    r'(<script type="application/json" id="us-cal-data"[^>]*>)(.*?)(</script>)', re.S)

# ---------------------------------------------------------------- 指标定义

CAT_DEF = collections.OrderedDict([
    ('econ', '经济'),
    ('pol', '政治与治理'),
    ('dip', '外交与安全'),
    ('mkt', '交易日历'),
])

TOPIC_DEF = collections.OrderedDict([
    ('price', '物价'),
    ('labor', '就业与薪酬'),
    ('growth', '增长与消费'),
    ('trade', '贸易与外部平衡'),
    ('money', '货币与金融监管'),
    ('fiscal', '财政与住房'),
    ('tech', '科技与投资安全'),
    ('energy', '能源与环境'),
    ('security', '安全与地缘'),
    ('election', '选举与政治程序'),
    ('calendar', '假期与时制'),
])

ACTOR_DEF = collections.OrderedDict([
    ('exec', '行政部门'),
    ('agency', '独立监管机构'),
    ('congress', '国会'),
    ('fed', '美联储'),
    ('court', '司法'),
    ('stats', '统计机构'),
    ('intl', '外国政府或多边组织'),
    ('none', '无主导主体'),
])

# ---------------------------------------------------------------- 分类规则

# 统计发布：按发布机构与指标族识别，顺序即优先级
STAT_RULES = [
    (r'非农就业报告', 'labor'),
    (r'CPI', 'price'),
    (r'PPI', 'price'),
    (r'PCE', 'price'),
    (r'GDP', 'growth'),
    (r'零售电商', 'growth'),
    (r'零售销售', 'growth'),
    (r'国际交易与对外投资头寸', 'growth'),
    (r'就业成本指数', 'labor'),
    (r'薪酬成本调查', 'labor'),
    (r'贸易差额', 'trade'),
    (r'进出口价格', 'trade'),
]

# 外交与安全：多边机制与双边磋商节点。议题按机制的**主要议程**定，不一律归到「安全」
DIP_RULES = [
    (r'Quad|四方安全对话', 'security', 'intl'),
    (r'慕尼黑安全会议', 'security', 'intl'),
    (r'东盟', 'security', 'intl'),
    (r'G20.*外长', 'security', 'intl'),
    (r'G20', 'money', 'intl'),                 # 领导人峰会、财长会与 Sherpa 会以宏观经济议程为主
    (r'IMF|世界银行', 'money', 'intl'),
    (r'APEC', 'trade', 'intl'),
    (r'达沃斯', 'money', 'intl'),              # 世界经济论坛，议题以宏观与商业为主
    (r'COP\d', 'energy', 'intl'),
    (r'关税休战', 'trade', 'exec'),
    (r'以色列', 'election', 'intl'),
]

# 政治与治理：选举与国会程序、行政规则制定、贸易救济措施
POL_RULES = [
    (r'中期选举日|大选日', 'election', 'exec'),
    (r'就职典礼', 'election', 'exec'),
    (r'国会开幕|国会联席会议|计点选举人票', 'election', 'congress'),
    (r'选举人', 'election', 'exec'),
    (r'拨款截止', 'fiscal', 'congress'),
    (r'USMCA', 'trade', 'exec'),
    (r'301 条款|关税暂停', 'trade', 'exec'),
    (r'对外投资安全计划', 'tech', 'exec'),
    (r'压力测试|资本计划规则|资本缓冲', 'money', 'fed'),
    (r'稳定币|加密资产', 'money', 'agency'),
    (r'EPA|可再生燃料|三氯乙烯', 'energy', 'agency'),
    (r'住房法|机构购房', 'fiscal', 'exec'),
    (r'意见期|规则生效|新规', 'money', 'agency'),
]

# 个别条目的手工归类：规则判错或需要专门口径时在此覆盖，键为 (日期, 标题)
OVERRIDES = {
    # —— 2027-01-02 日更新增 ——
    #    (1) 众议院能源与商业委员会 2027-02-09 AI 企业领袖听证：国会听证（congress），
    #        议题为前沿 AI 风险与监管护栏，属科技与投资安全（tech）——
    ('2027-02-09', '众议院能源与商业委员会 AI 企业领袖听证'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'congress'},
    #    (2) 乌克兰 TPS 自动延期届满：国土安全部未作认定触发的法定自动延期，
    #        按移民就业身份归就业与薪酬（labor）、行动机关（agency）——
    ('2027-04-19', '乌克兰临时保护身份（TPS）自动延期届满'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},
    # —— 2027-01-01 日更新增（12-30 白宫精炼铜 232 公告与 AGOA 延期公告）：兜底规则
    #    无关键词可匹配，按所监管对象领域逐条给出；关税为总统公告（exec），
    #    AGOA 届满日由公法 119-103 第 2008 条设定（congress）——
    ('2027-01-01', '232 条款精炼铜关税生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 条款精炼铜 15% 关税
    ('2028-01-01', '232 条款精炼铜关税上调至 30%'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 条款精炼铜关税提至 30%
    ('2028-12-31', '《非洲增长与机遇法案》（AGOA）免税待遇届满（延期后）'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'congress'},     # 公法 119-103 第 2008 条延至 2028 年底
    # —— 2026-12-26 日更新增（12-28 联邦公报第 246 期）：兜底规则把「规则生效」判成
    #    money/agency；危险材料运输分类与包装安全，按所监管对象归安全（security）——
    ('2027-01-27', 'PHMSA 危险材料国际标准协调规则生效'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 危险货物运输安全标准
    # —— 2026-12-25 日更新增（12-24 白宫备忘录 + 12-28 联邦公报第 244 期）：
    #    兜底规则把「规则生效」判成 money/agency、备忘录期限无规则可匹配，逐条覆盖 ——
    ('2027-01-27', 'PBGC 福利超付追偿规则修订生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 养老金超付追偿，属退休与薪酬给付
    ('2027-02-26', 'FCC 限制非互惠经济体测试实验室与认证机构规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 设备授权测试认证与供应链安全
    ('2027-03-24', '白领岗位外迁总统备忘录联邦采购评估期限'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'exec'},         # 白领岗位外迁与联邦采购用工
    # —— 2026-12-16 日更新增（12-15 联邦公报刊发）：规则兜底把「规则生效」一律判成 money/agency，
    #    本批按所监管对象领域逐条覆盖；FSOC 与 HUD 标题不含兜底关键词，须显式给出 ——
    # BIS 量子与半导体出口管制属科技与投资安全
    ('2026-12-15', 'BIS 关键量子与半导体技术全球许可规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},
    # FSOC 非银机构认定指引属金融监管
    ('2027-01-14', 'FSOC 非银行金融机构认定指引生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},
    # FERC 零基监管预算日落条款属能源监管
    ('2027-01-29', 'FERC 零基监管预算行政令实施规则生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},
    # HUD HOTMA 合规日延期属住房资助项目合规，归 fiscal
    ('2028-01-01', 'HUD HOTMA 第 102、104 条合规日延期生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},
    # —— 2026-12-14 日更新增：能源部撤销消费类烹饪产品能效标准，兜底规则无法识别
    #    「撤销」类标题；所监管对象为家电能效，归 energy ——
    ('2026-12-14', 'DOE 消费类烹饪产品能效标准撤销生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},
    # 抵押服务规则属住房金融合规，归 fiscal（财政与住房）；兜底规则无法识别 Reg X
    ('2027-03-01', 'CFPB 抵押贷款服务规则修订生效（Regulation X）'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},
    ('2026-11-02', '美联储压力测试透明度新规生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'fed'},
    ('2026-12-01', '美联储资本计划规则与压力资本缓冲修订生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'fed'},
    ('2027-01-18', 'OCC 稳定币发行实施规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},
    ('2027-01-09', '301 条款造船等行业关税暂停届满'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},
    # —— 2026-12-17 日更新增：美国对尼加拉瓜 301 关税分阶段上调，标题不含兜底关键词
    #    （「税率上调」非「关税措施」），按美方单边关税措施归贸易 / 行政 ——
    ('2027-01-01', '美国对尼加拉瓜 301 关税税率上调生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},
    ('2027-07-01', 'USMCA 2027 年度联合审查'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},
    # 规则类归 pol；所监管对象为联邦部门雇员申诉程序，故 topic=labor
    ('2027-04-08', 'EEOC 联邦部门平等就业机会申诉规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},
    ('2026-12-11', '联邦政府拨款截止日'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'congress'},
    ('2026-11-03', '2026 年中期选举日'):
        {'cat': 'pol', 'topic': 'election', 'actor': 'exec'},
    ('2028-11-07', '2028 年美国总统与国会大选日'):
        {'cat': 'pol', 'topic': 'election', 'actor': 'exec'},
    ('2029-01-20', '美国总统就职典礼'):
        {'cat': 'pol', 'topic': 'election', 'actor': 'exec'},
    ('2027-01-10', '中美关税休战延期期满'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},
    # —— 2026-12-05 日更新增：法案签署类，规则兜底无法识别「签署成法」，
    #    所监管对象为环境审查与能源基础设施许可，故归 energy、actor 记国会 ——
    ('2026-12-03', '《2026 年两党美国可负担性与就业法》签署成法'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'congress'},
    # —— 2026-11-01 日更新增：规则兜底会把「意见期/规则生效」一律判成 money，
    #    但下列条目的主议题并非金融监管，按议题实际归属手工归类 ——       # 频谱与卫星通信属科技议题     # 联邦支付政策归财政      # 进口申报规则归贸易      # 免税包裹申报规则归贸易     # LNG 授权归能源
    ('2027-01-01', 'CMS 2027 日历年度 Medicare 终末期肾病等支付规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},     # 医保报销规则归财政
    ('2027-02-01', '美国总统向国会提交 2028 财年预算案（法定最迟日）'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'exec'},       # 预算案由行政部门提交
    # —— 2026-11-02 日更新增：本批为联邦公报 09—11 月刊发的监管节点，
    #    兜底规则会把「意见期/生效」一律判成 money/agency，逐条按所监管对象领域覆盖 ——
    ('2026-11-09', 'IRS 车贷利息扣除最终规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'exec'},
    ('2026-11-30', 'CMS GLOBE 药品定价模型生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},
    ('2026-11-30', 'NHTSA CAFE 规则 III 生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},
    ('2026-12-14', 'EPA TSCA 重要新用途规则 26-1 生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},
    ('2026-12-14', 'EPA 清洁水法设施应急计划合规日延期生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},
    ('2027-01-04', '劳工部 PBM 费用披露规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},
    # —— 2026-11-03 日更新增：6 条监管规则 + 1 条 232 条款总统公告 + 1 条外交节点。
    #    兜底规则把含「意见期/规则生效」的条目一律判成 money/agency，本批按所监管
    #    对象领域逐条覆盖；俄乌会谈、G7 接任、232 报告期限三类标题不匹配任何规则，
    #    必须显式覆盖，否则 classify() 返回空值、check 判为不一致 ——      # 非移民雇员身份与居留衔接，属用工议题      # 联邦采购与扶持项目门槛，归财政      # 银行准入与展业规则
    ('2026-11-30', 'USCIS EB-5 移民投资费用规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 政府收费调整      # 消费品规格标准，归消费
    ('2027-04-26', '232 条款机器人与工业机械进口谈判 180 日报告期限'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 美方单边贸易措施程序节点
    ('2026-11-10', '美方斡旋的俄乌工作层级会谈（阿布扎比）'):
        {'cat': 'dip', 'topic': 'security', 'actor': 'exec'},      # 美方斡旋的俄乌谈判
    ('2027-01-01', '美国接任 G7 主席国'):
        {'cat': 'dip', 'topic': 'money', 'actor': 'exec'},         # G7 议程以宏观经济为主，同 G20 口径
    # —— 2026-11-04 日更新增：5 条第 232 条总统公告 + 18 条监管规则。
    #    232 公告标题不含「意见期/规则生效」，不匹配任何规则，必须显式覆盖；
    #    监管规则一律被兜底判成 money/agency，按所监管对象领域逐条改写。
    #    医保交易所资格（2026-11-27）、EPA 温室气体报告（2026-11-30）、
    #    医保价格透明度（2026-12-07）三条与规则判定一致，不设覆盖 ——
    ('2026-12-04', '232 条款多晶硅及衍生品最低进口价与 15% 从价税生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 关税措施，同 2027-04-26 机器人条口径
    ('2027-01-01', '232 条款木材制品关税税率上调生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 提税时点
    ('2027-02-09', '232 条款无人机关键零部件 25% 关税生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 零部件关税时点
    ('2027-01-05', '232 条款商用飞机与航发进口谈判 180 日报告期限'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 谈判程序节点
    ('2027-04-20', '232 条款风电设备进口谈判 180 日报告期限'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 谈判程序节点      # 跨境资金税务处理，归税收       # 联邦雇员休假资格，属用工议题       # 进口准入与检疫条件       # 商船建造与航运扶持       # 食品供应链记录与进口合规        # 自动驾驶车辆认证标准
    ('2026-11-25', 'FCC 视频节目闭路字幕规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 电信与媒体监管
    ('2026-11-25', 'NRC 采认能源部与战争部既有授权规则生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 核反应堆许可      # 教育捐赠税收抵免
    ('2026-12-01', 'IRS 联邦奖学金税收抵免临时规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 同上，临时规则配套
    ('2026-12-03', 'NRC 许可争议裁决程序简化规则生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 核设施许可程序       # 航运救济与进口限制       # 跨境运输申报       # 肉品进口条件       # 跨境危险品运输规则      # LNG 设施安全
    ('2027-01-04', 'CMS 器官获取组织覆盖条件修订生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},       # 医保支付与供给准入
    ('2027-01-04', 'HHS 残障歧视规则修订生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 受资助项目用工与准入义务
    # —— 2026-11-05 日更新增：24 条新条目（20 条联邦监管规则生效节点 + 3 条授权与
    #    许可到期 + 1 条合规日延期）。兜底规则把含「规则生效」的条目一律判成
    #    money/agency，标题不含「规则生效」的条目则落空、check 会判为无法归类，
    #    故逐条按所监管对象领域或事项性质显式覆盖 ——
    ('2026-11-12', 'EPA 科罗拉多 Class VI 注入井首要权限生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 碳封存与地下注入控制
    ('2026-11-16', '劳工部失业补偿数据披露规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 失业保险用工与稽核事项
    ('2026-11-18', 'OPM 行政休假与人员重组规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦雇员休假与用工事项
    ('2026-11-18', 'OPM 高级专业人员绩效管理规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦雇员考评与任用事项
    ('2026-11-25', 'FCC 机器人电话同意撤销规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 电信与外呼管理
    ('2026-11-27', 'EPA 甲醛复合木制品标准更新生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 室内空气与建材环保标准
    ('2026-11-27', 'DOJ 枪支经销商雇员背景核查规则生效'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 枪支管理与背景核查
    ('2026-11-30', 'OPM 战略人力资源管理规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦机构人力资本管理
    ('2026-11-30', 'HHS 子女抚养执行减负规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 社会福利项目执行与分担
    ('2026-12-04', 'NCUA 法定留置权移除规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},       # 信用合作社担保权益
    ('2026-12-07', 'DOE 商用暖风炉能效测试程序撤回生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 商用暖通设备能效
    ('2026-12-14', 'OPM 家庭与医疗休假法修订生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦雇员休假资格
    ('2026-12-14', 'FDA 食盐替代品标准生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 食品与药品监管，循库内健康类归 fiscal 口径
    ('2026-12-21', 'NRC 核材料许可豁免规则生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 核材料许可与豁免
    ('2026-12-04', 'NRC 撤回 AP1000 设计认证续期规则'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 核电机组设计认证规则撤回（原 2026-12-28 生效条目已删）
    ('2026-12-28', 'HHS 健康信息技术去监管规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 医疗信息化与支付衔接
    ('2026-12-28', 'USDA 农宅担保贷款 ADU 条款生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 住房与农村抵押融资
    ('2026-12-29', 'CPSC 车库门安全标准生效'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 消费产品安全标准
    ('2027-01-19', 'OPM 取消职级晋升限制规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦职位晋升与用工事项
    ('2027-07-01', '教育部认证改革规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 学历认证与教育劳动力事项
    ('2026-12-31', 'EXIM 出口信贷授权与 CTEP 计划届满'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'congress'},    # 须国会重新立法授权
    ('2026-12-31', '柴油燃油紧急税收减免到期'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'exec'},        # 行政部门税收减免期届满
    ('2027-04-07', 'OFAC 第 135 号通用许可（俄产柴油）到期'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 美方单边制裁许可期限
    ('2027-03-01', 'DOE 新建筑化石燃料限制废止合规日延期生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 联邦建筑清洁能源合规
    # 2026-11-06 批次：总统公告的行政行为 + 联邦监管规则
    ('2026-11-05', '美国延续四项国家紧急状态'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'exec'},      # 美方单边制裁与对外投资限制的年度延续
    ('2026-11-20', '美国消音器出口管制改由 EAR 统一实施'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 军品与两用物项出口管制轨道转换
    ('2026-12-07', 'FCC 卫星宽带频谱共享现代化规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 频谱与卫星宽带
    ('2026-12-28', 'DOE 联邦资助项目反歧视规定废止生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦资助项目用工与合规义务
    ('2027-01-04', 'EPA 重要新用途规则 25-3.5e 生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # TSCA 化学品监管
    ('2027-01-15', 'FDA 撤销 FD&C 红 3 号色素使用规定生效'):
        {'cat': 'pol', 'topic': 'growth', 'actor': 'agency'},      # 食品与药品配料规格
    ('2027-02-01', '交通部航空延误与取消原因分类规则生效'):
        {'cat': 'pol', 'topic': 'growth', 'actor': 'agency'},      # 航空运输的报送口径
    ('2027-02-04', 'FDA 非临床试验术语规则生效'):
        {'cat': 'pol', 'topic': 'growth', 'actor': 'agency'},      # 药品非临床研究提交规范
    ('2027-07-01', '教育部学生贷款与收入问责规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 联邦学生贷款与院校资格
    ('2027-12-31', '232 条款铝钢铜关税过渡税率届满'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 金属进口关税的阶段性安排
    ('2028-01-01', '232 条款铝钢铜关税切回基准税率'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 同上，税率切换节点
    ('2028-01-01', 'FinCEN 投资顾问反洗钱规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},       # 金融监管（反洗钱）
    ('2033-03-07', 'FDA 药品国家药品码格式统一规则生效'):
        {'cat': 'pol', 'topic': 'growth', 'actor': 'agency'},      # 药品标识与追溯编码
    # 2026-11-07 批次：补入联邦公报 2026-11-06 新刊期与前几轮遗漏的已公布节点。
    # 兜底规则把含「规则生效 / 新规」的条目一律判 money/agency，且不读条目自带指标，
    # 故本批 14 条全部手工归类。
    ('2026-10-19', '美国延续三项国家紧急状态'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'exec'},      # 制裁类国家紧急状态的年度延续
    ('2026-11-10', 'BIS 实体清单关联方规则恢复实施'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 两用物项出口管制的关联方穿透规则
    ('2026-12-07', 'USDA WIC 线上订购与食品配送规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 联邦营养援助福利计划
    ('2026-12-31', '后量子密码迁移试点完成期限'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'exec'},          # 联邦信息系统密码技术迁移
    ('2027-01-01', '国防供应链豁免终止'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'exec'},      # 国防生产法下的采购豁免
    ('2027-01-01', 'CMS 医院门诊与手术中心支付规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 医保支付规则（与库内 CMS 口径一致）
    ('2027-01-05', 'CBP 外国进口记录人强化要求生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'agency'},       # 进口申报与记录人责任
    ('2027-01-05', '劳工部注册学徒计划反歧视规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 学徒用工与反歧视义务
    ('2027-01-20', 'CBP 邮政小额豁免正式报关合规期延至 1 月 20 日'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'agency'},       # 直邮进口申报合规期限
    ('2027-04-02', '仿制药关税复审报告期限'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 232 条款适用范围的复审报告节点
    ('2027-09-14', '对古巴敌国贸易法授权延续届满'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'exec'},      # 敌国贸易法授权的年度延续
    ('2027-09-21', 'H-1B 非移民工人入境限制公告延长届满'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'exec'},         # 外籍技术劳工准入限制
    ('2029-01-20', '232 条款药品关税零税率适用截止'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 药品关税的阶段性优惠截止
    ('2030-04-02', '232 条款药品关税税率上调至 100%'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 药品关税税率上调节点
    # 2026-11-08 批次：14 条新节点（联邦公报已公布的规则生效/失效/合规期限 + 一条中美双边通话）。
    # 兜底规则把含「规则生效 / 新规」的条目一律判 money/agency，且不读条目自带指标，
    # 故本批 14 条全部手工归类。
    ('2026-11-06', '中美经贸牵头人视频通话'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},          # 中美经贸磋商机制的双边节点
    ('2026-12-03', 'BIS 多晶硅囤积限制规则届满'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'agency'},       # 多晶硅进口调整前的囤积监控规则
    ('2026-12-31', 'BIS 集成电路设计者资格申请截止'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 半导体设计者的出口许可资格
    ('2027-02-01', 'CMS 保险代理人与经纪商注册临时禁令届满'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 联邦医疗保险市场准入（与库内 CMS 口径一致）
    ('2027-02-04', 'SEC 投资公司小企业与小组织定义修订生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},       # 基金与投资顾问的小实体认定
    ('2027-03-10', 'EPA 温室气体报告报送期限延至 3 月 10 日'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 温室气体排放数据报送
    ('2027-06-16', 'CMS 医保认证机构监管与利益冲突规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 医保资质认定与支付链条
    ('2027-06-21', 'EPA PCE 与 CTC 初始监测合规期限'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # TSCA 化学品工作场所保护计划
    ('2027-07-04', 'FCC 上层 C 波段竞争性拍卖法定截止日'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 频谱拍卖与 5G 频谱供给
    ('2027-08-27', 'BIS 黑粉与钨废料销售分配令届满'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 国防生产法下的关键矿产分配与出口限制
    ('2027-09-20', 'EPA PCE 与 CTC 暴露限值与呼吸防护合规期限'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # TSCA 化学品职业暴露合规
    ('2027-12-20', 'EPA PCE 暴露控制计划合规期限'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # TSCA 化学品暴露控制计划
    ('2028-01-01', 'CFPB 小企业贷款数据报送合规期限'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},       # ECOA 小企业信贷数据报送（金融监管）
    ('2030-12-31', 'EPA 南加州 PM2.5 达标期限延至'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},      # 空气质量达标期限（EPA 规则）
    # 2026-11-10 批次：4 条。G7 无对应 DIP_RULES 规则（会被判空），CMS 与 BIS 条目会被兜底判
    # money/agency 或判空，故逐条手工归类。
    ('2026-11-09', 'G7 外长会议（巴黎）'):
        {'cat': 'dip', 'topic': 'security', 'actor': 'intl'},      # 七国集团外长会，美国为成员方
    ('2026-12-05', 'CMS 联邦医疗保险药品价格谈判规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 医保药价谈判（与库内 CMS 口径一致）
    ('2027-01-01', 'CMS 2027 年医师费用表支付规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 医师费用表与 B 部分支付规则
    ('2027-01-11', 'BIS 实体清单关联方规则恢复实施'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},    # 出口管制关联方许可要求
    # 2026-11-11 批次：3 条。三项指标均无对应规则可判（301 豁免与 AGOA 不匹配现有 trade 模式、
    # FinCEN 条目不以「规则生效」表述），故逐条手工归类。
    ('2026-12-10', 'FinCEN 对 MEXC Global 特别措施生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},       # 反洗钱特别措施，监管对象为金融机构
    ('2027-01-01', '终止卢旺达与南非 AGOA 优惠待遇生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 美方单边贸易优惠的终止
    ('2027-01-09', '对华 178 项 301 关税豁免期满'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},         # 301 产品排除措施到期，恢复加征
    # 2026-11-12 批次：2 条。HUD 条虽含「规则生效」但监管对象为住房援助资格，兜底会误判 money；
    # FCC 条不含任何规则关键词，classify() 返回空值，必须显式覆盖。
    ('2026-12-14', 'HUD 住房援助身份核验规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},      # 住房援助资格核验，归财政与住房
    ('2027-01-11', 'FCC 废止全国电视所有权上限生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},        # 媒体所有权监管，归科技与信息
    # 2026-11-13 批次：2 条。两条均为规则生效，但兜底规则（「规则生效」→ money/agency）会把
    # 监管对象判错：MSHA 的监管对象是矿山用工安全，FDA 的是食品着色剂规格。
    ('2026-12-14', 'MSHA 五项矿山安全规章废止生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},       # 矿山职业安全规章，按用工合规归劳动
    ('2027-01-11', 'FDA 三种氯代溶剂着色剂用途撤销生效'):
        {'cat': 'pol', 'topic': 'growth', 'actor': 'agency'},      # 食品着色剂规格，循库内 FDA 食品规则口径
    # 2026-11-16 批次：3 条。两条首脑会晤不匹配任何 DIP_RULES（会被判空），
    # FISA 702 的「届满」也不在 POL_RULES 关键词表内。
    ('2026-11-19', '中美元首双边会晤（深圳）'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},          # 议程为贸易协议落实与稀土，按经贸归 trade
    ('2026-11-19', '美中俄三方领导人会晤（深圳）'):
        {'cat': 'dip', 'topic': 'security', 'actor': 'exec'},       # 议题为核武库与地区冲突，归安全
    ('2027-03-17', 'FISA 第 702 条既有监控授权届满'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'congress'},   # 情报授权续期属国会程序，归政治与治理
    # 2026-11-17 批次：2 条。BIS 规则含「规则生效」会被兜底判 money/agency；
    # Head Start 的「修订生效」不在 POL_RULES 关键词表内，classify() 返回空值。
    ('2026-11-19', 'BIS 远程访问先进半导体规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},         # 出口管制所监管对象为先进计算，归科技与投资安全
    ('2027-01-15', 'HHS Head Start 绩效标准修订生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},        # 实质删除的是员工工资与福利要求，归就业与薪酬
    # 2026-11-18 批次：1 条。标题为「规则修订生效」，兜底关键词「规则生效」不命中，
    # classify() 返回空值；监管对象是通信基础设施的环境审查程序，归科技与投资安全。
    ('2026-12-17', 'FCC 国家环境政策法实施规则修订生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},         # 电信基础设施环评程序，归科技
    # 2026-11-19 批次：2 条。两条均含「规则…生效」，兜底会判 money/agency，
    # 但监管对象分别是医疗信息隐私与退休计划缴费，均非金融监管，须显式覆盖。
    ('2027-01-19', 'HHS HIPAA 隐私规则修订生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},       # 医疗隐私规则，循库内 HHS 健康规则口径归财政；生效日据 2026-23429 由 01-18 更正为 01-19
    ('2027-01-19', 'IRS 退休计划自动加入规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},       # 税法典退休计划条款，循库内 IRS 税收规则口径
    # 2026-11-20 批次：1 条。双边经贸机制会议，标题不含 DIP_RULES 任一关键词（会被判空）。
    ('2026-11-13', '中美贸易理事会首次会议'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},          # 中美经贸磋商机制下的机制性会议
    # 2026-11-21 批次：2 条。EO 14412 的 180 日节点与试点完成日，标题不含规则类关键词（会被判空）；
    # 原库内把「试点完成」误记为 2026-12-31，经 91 FR 38483 原文更正为 12-19 启动、2027-12-31 完成。
    ('2026-12-19', '后量子密码迁移试点启动期限'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'exec'},           # 联邦信息系统后量子迁移启动节点
    ('2027-12-31', '后量子密码迁移试点完成期限'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'exec'},           # NIST 试点完成期限
    # 2026-11-22 批次：1 条。含「规则生效」，兜底会判 money/agency，但监管对象是
    # FLSA 项下的用工身份认定（并非金融监管），须显式覆盖。
    ('2027-01-22', '劳工部独立承包人认定规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},        # 雇员与独立承包人身份认定，属用工议题
    # 2026-11-23 批次：2 条。外国选举不在 DIP_RULES 关键词表内（仅「以色列」单列）、
    # 参院党团领袖选举也不匹配任何 POL_RULES，两条均会被判空，必须显式覆盖。
    ('2026-11-29', '西班牙议会选举'):
        {'cat': 'dip', 'topic': 'election', 'actor': 'intl'},       # 外国选举，循库内以色列大选口径归外交
    ('2026-12-01', '参议院民主党领袖选举'):
        {'cat': 'pol', 'topic': 'election', 'actor': 'congress'},   # 国会党团领袖选举，属政治程序
    # 2026-11-25 批次：1 条。双边工作组会议，标题不含 DIP_RULES 任一关键词（会被判空）。
    ('2026-11-23', '中美农业工作组首次会议（北京）'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},          # 中美贸易理事会下设农业工作组，循 11-13 贸易理事会口径
    # 2026-12-01 批次：1 条。州级联邦众议院决选，标题不含 POL_RULES 任一关键词会被判空；
    # 属美国选举程序（非外国选举），故归 pol 而非 dip。
    ('2026-12-12', '路易斯安那第 5、第 6 选区联邦众议院决选'):
        {'cat': 'pol', 'topic': 'election', 'actor': 'congress'},   # 众议院席位决选，属国会构成与选举程序
    # 2026-12-03 批次：1 条。含「规则生效」，兜底判 money/agency；监管对象是管制药品的
    # 远程医疗处方注册，循库内 HHS 健康规则口径归 fiscal，不按金融监管处理。
    ('2027-01-01', 'DEA 远程医疗特别注册规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},       # 远程医疗开具管制药品的注册制度，属健康监管
    # 2026-12-10 批次：4 条。含「规则生效」，兜底判 money/agency；按所监管对象领域改判。
    ('2027-01-07', '《美国安全无人机法》关联要素清单生效'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},      # 无人机供应链限制，属采购安全
    ('2027-01-08', 'OPM 联邦雇员绩效与纪律问责规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 与 OPM 五项人事规章同口径，记 labor
    ('2027-01-09', 'FinCEN 对 MEXC Global 特别措施生效（延期后）'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},         # 反洗钱特别措施，属金融监管
    ('2027-02-08', 'CFTC 预测市场公共利益认定规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},         # 事件合约上市范围，属金融监管
    ('2027-02-16', '劳工部 ERISA 另类资产受托责任规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},        # 雇员退休福利受托义务，循库内福利类口径
    # 2026-12-12 批次：6 条。四条用工类监管规则（H-2B 增额、Head Start 替代、
    # H-1B/PERM 工资、EEOC 报表撤销）兜底会被判 money/agency 或判空，按所监管
    # 对象领域统一归 labor；NSPM-19 与新一轮拨款截止不匹配任何关键词，显式覆盖。
    ('2026-12-10', 'H-2B 签证 FY2027 补充额度生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 临时非农劳工名额，属用工议题
    ('2026-12-11', 'HHS 废止并替换 Head Start 绩效标准生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 与 2027-01-15 Head Start 同口径，归就业与薪酬
    ('2027-01-10', 'NSPM-19 联邦网络资产清点期限'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'exec'},            # 备忘录设定的联邦系统清点与替换节点，归科技
    ('2027-02-09', '劳工部 H-1B 与 PERM 现行工资规则生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 现行工资计算，属用工与薪酬
    ('2027-02-09', 'EEOC 取消 EEO-1 至 EEO-6 报表要求生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 雇主报送义务撤销，属用工合规
    ('2027-03-19', '联邦政府拨款截止日'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'congress'},      # 新 CR 届满日，同 2026-12-11 口径
    # —— 2026-12-13 日更新增：法院禁令与拨款法签署两类标题不含既有规则关键词，
    #    兜底无法归类，须显式覆盖 ——
    ('2026-12-11', 'HUD 混合身份住房规则被法院禁令暂缓生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'court'},         # 住房补贴资格规则被法院暂缓，属司法对行政规则的干预
    ('2026-12-12', 'H.R.1520 持续拨款法签署成法'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'congress'},      # 拨款法签署，同 2027-03-19 口径
    # —— 2026-12-15 日更新增：G20 场边双边贸易协定谈判实质完成两条，标题不含
    #    DIP_RULES 任一关键词（无法归类），按双边经贸磋商节点归外交与安全 ——
    ('2026-12-14', '美越宣布互惠贸易协定谈判实质完成'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},           # 双边经贸磋商节点，与中美经贸机制同口径
    ('2026-12-14', '美印宣布临时双边贸易协定谈判实质完成'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},           # 双边经贸磋商节点，与中美经贸机制同口径
    # —— 2026-12-18 日更新增：4 条（1 条行政令关闭联邦机构、3 条规则/公告生效），
    #    标题不含既有规则关键词或会被兜底判 money/agency，须显式覆盖 ——
    ('2026-12-24', '联邦行政机构 12 月 24 日关闭（圣诞前夜）'):
        {'cat': 'pol', 'topic': 'calendar', 'actor': 'exec'},        # 总统行政令（EO 14444）关闭联邦机构，属假期与联邦运作日历节点
    ('2027-01-19', '财政部联邦机构支付无纸化规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},        # 联邦支付方式（纸质支票例外收紧），属财政支付管理
    ('2027-01-19', 'FCC 无人机蜂窝频段使用规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},          # 800 MHz 蜂窝频谱供无人机使用，属频谱监管
    ('2027-02-16', '终止苏丹临时保护身份（TPS）生效'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 外籍国民居留身份与工作许可，循库内 H-1B/非移民身份口径归 labor
    # —— 2026-12-19 日更新增：1 条（美哥互惠贸易协定框架联合声明），标题不含既有
    #    规则关键词会被判空，按双边经贸磋商节点归 dip/trade，与美越、美印同口径 ——
    ('2026-12-16', '美哥发表互惠贸易协定框架联合声明'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},           # 双边经贸磋商节点，与美越/美印同口径
    # —— 2026-12-20 日更新增：5 条（实体清单增列、众院芯片法案表决、特埃会晤、两项太空出口规则生效），
    #    标题不含既有规则关键词或会被兜底判 money/agency，须显式覆盖 ——
    ('2026-12-18', 'BIS 实体清单新增 47 个实体生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},          # BIS 实体清单出口管制，属科技与投资安全
    ('2026-12-21', '众议院表决五项芯片出口管制法案'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'congress'},        # 国会程序（众院院会表决），属科技与投资安全
    ('2026-12-22', '特朗普在海湖庄园会见以色列总理艾森科特'):
        {'cat': 'dip', 'topic': 'security', 'actor': 'exec'},        # 美以领导人外交会晤，属安全与地缘
    ('2027-06-01', 'BIS 太空出口管制综合改革规则生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'agency'},          # 出口管制规则生效，属科技与投资安全
    ('2027-06-01', '国务院 ITAR 军品清单太空相关条款修订生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'exec'},            # 国务院军品出口管制规则，属科技与投资安全
    # —— 2026-12-21 日更新增：1 条（2027 财年国防授权法未成法致逾 30 项军人奖金与特殊津贴授权 12-31 届满），
    #    属国防授权与军人薪酬，归政治与治理 / 安全与地缘，主体为国会 ——
    ('2026-12-31', '逾 30 项军人奖金与特殊津贴授权届满'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'congress'},
    # —— 2026-12-22 日更新增：1 条（232 条款无烟煤 100% 关税生效），属美方单边关税措施，归政治与治理 / 贸易 ——
    ('2027-01-11', '232 条款无烟煤 100% 关税生效'):
        {'cat': 'pol', 'topic': 'trade', 'actor': 'exec'},
    # —— 2026-12-23 日更新增：3 条（BIS 黑粉定义扩大、国务院 ITAR 豁免与一般许可、DOE 反歧视规定再度延期），
    #    均为监管规则生效节点，兜底规则无法识别标题，须显式覆盖 ——
    ('2027-01-05', 'BIS 黑粉定义扩大与许可申请要求生效'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},      # 关键矿产回收料出口许可，与 2027-08-27 分配令同口径归安全
    ('2027-02-22', '国务院 ITAR 再出口与再转让豁免规则生效'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'exec'},        # 军品出口管制（ITAR）豁免，属安全与地缘
    ('2027-06-21', 'DOE 联邦资助项目反歧视规定废止生效（延期后）'):
        {'cat': 'pol', 'topic': 'labor', 'actor': 'agency'},         # 承前 2026-12-28 同日历条目口径，归用工与薪酬
    # —— 2026-12-24 日更新增：9 条（农业法案签署成法、财政部稳定币州监管规则安全港、FinCEN 吹哨人规则、
    #    IRS 退税型税收抵免资格限制、BOEM 海上油气财务保证、SNAP 行政令首轮拟议规则期限、
    #    SEC 废止 Reg NMS 交易通盘规则、中美关税休战延至 2027-07-10、EPA TCE 合规期限延至）——
    ('2026-12-23', '《2026 年农业、食品与国家安全法》签署成法'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'congress'},      # 农业项目与 SNAP 拨款授权成法，同 H.R.1520 签署条口径
    ('2027-01-18', '财政部 GENIUS 法州监管实质相似规则过渡安全港生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},         # 支付稳定币州级监管规则，与同日 OCC/FDIC 稳定币条目同口径
    ('2027-01-22', 'FinCEN 吹哨人激励与保护规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},         # 反洗钱与制裁执法激励规则
    ('2027-02-22', 'IRS 限制非合格外国人申领退税型税收抵免规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},        # 退税型税收抵免资格与联邦公共福利，归财政
    ('2027-02-22', 'BOEM 海上油气租赁财务保证规则生效'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},        # 海上油气租赁财务保证，归能源与环境
    ('2027-03-23', 'SNAP 诚信行政令首轮拟议规则期限'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'exec'},          # 总统行政令设定的 SNAP 规则拟定与州追偿期限
    ('2027-06-21', 'SEC 废止 Reg NMS 交易通盘规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},         # 证券市场结构规则废止，归货币与金融监管
    ('2027-07-10', '中美关税休战延期期满（延期后）'):
        {'cat': 'dip', 'topic': 'trade', 'actor': 'exec'},           # 中美关税休战延期，与 2027-01-10 旧条同口径
    ('2027-12-31', 'EPA TCE 部分合规期限延至'):
        {'cat': 'pol', 'topic': 'energy', 'actor': 'agency'},        # TSCA 化学品合规期限延长，归能源与环境
    ('2026-12-28', '美军对古巴哈瓦那港实施精确打击'):
        {'cat': 'dip', 'topic': 'security', 'actor': 'exec'},        # 美方单边军事行动，属安全与地缘，主导主体为行政部门
    # —— 2026-12-30 日更新增（12-29 动态与 12-30 联邦公报预阅）：
    #    停火生效无规则可匹配；法案自动生效属国会立法；两项规则兜底会把「规则生效」判成
    #    money/agency，按所监管对象分别归财政（特朗普账户）与金融监管（OCC 申诉程序）——
    ('2026-12-31', '俄乌新年停火生效（阿布扎比协议）'):
        {'cat': 'dip', 'topic': 'security', 'actor': 'exec'},        # 美方斡旋的俄乌停火节点，与 11-10 阿布扎比会谈同口径
    ('2027-01-01', '《2026 年出口管制现代化法案》（S. 6088）自动生效'):
        {'cat': 'pol', 'topic': 'tech', 'actor': 'congress'},        # 国会立法经总统不签不否自动成法，所管对象为先进芯片出口管制
    ('2027-03-01', 'IRS 特朗普账户出资试点最终规则生效'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'agency'},        # IRS 税收规则与家庭储蓄账户试点，同库内 IRS 规则口径归财政
    ('2027-03-01', 'OCC 银行申诉程序最终规则生效'):
        {'cat': 'pol', 'topic': 'money', 'actor': 'agency'},         # 银行监管申诉程序，归货币与金融监管
    # —— 2026-12-31 日更新增（12-30 白宫签署 103 项法案，含 S. 5985 / S. 1353）：
    #    FISA 届满与生效条件期限无规则可匹配；S. 5985 属国会立法延展授权，归国会程序 ——
    ('2027-02-13', 'FISA 第 702 条延期生效条件期限'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'agency'},      # 第 702 条延期生效条件由情报总监完成解密审查与认证，主体为行政部门
    ('2027-06-17', 'FISA 第 702 条授权届满（延期后）'):
        {'cat': 'pol', 'topic': 'security', 'actor': 'congress'},    # 与 2027-03-17 旧条同口径，情报授权续期属国会程序
    ('2031-12-31', 'EXIM 出口信贷授权与 CTEP 计划届满（延期后）'):
        {'cat': 'pol', 'topic': 'fiscal', 'actor': 'congress'},      # 与 2026-12-31 旧条同口径，出口信贷特许状授权属国会立法
}

# 统计发布的市场传导强度：同一指标族内部按「初值 > 修正 > 终值」「总量 > 分项」区分
IMPACT_BY_FAMILY = [
    (r'非农就业报告|CPI|PCE 物价指数|FOMC 议息会议', 'high'),
    (r'GDP 初值', 'high'),
    (r'GDP', 'mid'),
    (r'PPI|零售销售|贸易差额|就业成本指数|薪酬成本调查|进出口价格|零售电商|国际交易', 'mid'),
]


def classify(ev):
    """按规则给出三项指标；返回 dict（含 _from 说明依据，便于复核）。"""
    title = ev.get('title') or ''
    date = ev.get('d') or ''
    key = (date, title)
    if key in OVERRIDES:
        out = dict(OVERRIDES[key])
        out['_from'] = 'override'
        return out

    # ① 交易日历：联邦假日、休市安排与时制切换
    if ev.get('cat') in ('hol', 'mkt') or '联邦假日' in title:
        return {'cat': 'mkt', 'topic': 'calendar', 'actor': 'none', '_from': 'holiday'}
    if '冬令时' in title or '夏令时' in title:
        return {'cat': 'mkt', 'topic': 'calendar', 'actor': 'none', '_from': 'dst'}

    # ② 货币政策
    if 'FOMC' in title:
        return {'cat': 'econ', 'topic': 'money', 'actor': 'fed', '_from': 'fomc'}

    # ③ 统计发布
    for pat, topic in STAT_RULES:
        if re.search(pat, title):
            # 普查局与 BEA 联合发布，统一记统计机构
            return {'cat': 'econ', 'topic': topic, 'actor': 'stats',
                    '_from': 'stat:' + pat}

    # ④ 外交与安全
    for pat, topic, actor in DIP_RULES:
        if re.search(pat, title):
            return {'cat': 'dip', 'topic': topic, 'actor': actor, '_from': 'dip:' + pat}

    # ⑤ 政治与治理
    for pat, topic, actor in POL_RULES:
        if re.search(pat, title):
            return {'cat': 'pol', 'topic': topic, 'actor': actor, '_from': 'pol:' + pat}

    return {'cat': '', 'topic': '', 'actor': '', '_from': 'none'}


# ---------------------------------------------------------------- 假日口径

# 美股全天休市的假日族（NYSE/Nasdaq）。哥伦布日、退伍军人节照常交易，不在表内。
MARKET_CLOSED = ('元旦', '马丁·路德·金', '总统日', '华盛顿诞辰', '耶稣受难',
                 '阵亡将士', '六月节', '独立日', '劳工节', '感恩节', '圣诞')

# 归并标题时会丢掉的法定名称，补进备注（标题保持统一格式，事实不丢）
NAME_ALIAS = {'总统日': "法定名称为华盛顿诞辰日（Washington's Birthday）"}


def holiday_is_closed(ev):
    """按 note 的事实陈述判定该年该日的休市状态，判断不了才回落到假日族表。

    个别年份有例外：2027-12-31 是 2028 年元旦的联邦观察日，纽交所当日照常交易。
    """
    note = ev.get('note') or ''
    pos_closed = note.find('美股休市')
    pos_open = note.find('美股正常交易')
    if pos_closed >= 0 and (pos_open < 0 or pos_closed < pos_open):
        return True
    if pos_open >= 0:
        return False
    name = re.sub(r'（[^）]*）', '', ev.get('title') or '')
    return any(k in name for k in MARKET_CLOSED)


def fix_holiday(ev):
    """统一假日条目的 title 与 note 口径，返回改动 dict（可能为空）。

    标题统一为「节日名（联邦假日）」/「节日名（联邦假日，美股休市）」；
    备注去掉与标题重复的「联邦假日」段、统一「周一」写法与来源全称。
    """
    if ev.get('cat') not in ('hol', 'mkt') and '联邦假日' not in (ev.get('title') or ''):
        return {}
    closed = holiday_is_closed(ev)
    raw_title = ev.get('title') or ''
    name = re.sub(r'（[^）]*）', '', raw_title).strip()
    name = name.replace('华盛顿诞辰日', '总统日').replace('美国独立日', '独立日')
    # 耶稣受难日不在 OPM 联邦假日表内，只是纽交所休市日，标题不得写「联邦假日」。
    if '耶稣受难' in name:
        new_title = '%s（美股休市）' % name
    else:
        new_title = '%s（联邦假日%s）' % (name, '，美股休市' if closed else '')

    segs = [x.strip() for x in re.split(r'\s*·\s*', ev.get('note') or '') if x.strip()]
    body, src = [], ''
    for s in segs:
        m = re.match(r'^来源\s*[:：]\s*(.+)$', s)
        if m:
            src = m.group(1).strip()
            continue
        if re.fullmatch(r'联邦假日(（[^）]*）)?', s):
            continue
        s = re.sub(r'^联邦假日[，,]\s*', '', s)
        s = re.sub(r'星期([一二三四五六日天])', r'周\1', s)
        if s:
            body.append(s)
    if not body:
        body = ['美股休市' if closed else '美股正常交易']
    alias = NAME_ALIAS.get(name)
    if alias and not any('法定名称' in x for x in body):
        body.append(alias)
    src = re.sub(r'^美国人事管理局联邦假日安排', '美国人事管理局（OPM）联邦假日安排', src)
    new_note = ' · '.join(body + (['来源：' + src] if src else []))

    diff = {}
    if new_title != raw_title:
        diff['title'] = new_title
    if new_note != (ev.get('note') or ''):
        diff['note'] = new_note
    return diff


# ---------------------------------------------------------------- 读写

def load(path):
    with open(path, encoding='utf-8') as f:
        html = f.read()
    m = BLOCK_RE.search(html)
    if not m:
        sys.exit('错误：%s 中没有 id="us-cal-data" 数据块' % path)
    data = json.loads(m.group(2), object_pairs_hook=collections.OrderedDict)
    data.setdefault('events', [])
    return html, m, data


def cmd_check(args):
    _h, _m, data = load(args.portal)
    evs = data['events']
    bad = []
    for e in evs:
        got = classify(e)
        key = (e.get('d'), e.get('title'))
        if not got.get('cat'):
            bad.append((key, '无法归类', got['_from']))
            continue
        if got['cat'] not in CAT_DEF:
            bad.append((key, '非法 cat=%r' % got['cat'], got['_from']))
        if got['topic'] not in TOPIC_DEF:
            bad.append((key, '非法 topic=%r' % got['topic'], got['_from']))
        if got['actor'] not in ACTOR_DEF:
            bad.append((key, '非法 actor=%r' % got['actor'], got['_from']))
        # 已写入的数据与规则结果不一致时提示（改过规则没重跑 apply）
        for f in ('cat', 'topic', 'actor'):
            if e.get(f) and e.get(f) != got[f]:
                bad.append((key, '%s 数据=%r 规则=%r' % (f, e.get(f), got[f]), got['_from']))

    cur = collections.Counter(e.get('cat') for e in evs)
    print('条目 %d 条，规则可归类 %d 条' % (len(evs), len(evs) - len([b for b in bad if b[1] == '无法归类'])))
    print('当前分布：' + ' · '.join('%s=%d' % (CAT_DEF.get(k, k), cur[k])
                                   for k in CAT_DEF if cur.get(k)))
    # 建议项：格内标签宽度与「对象 + 动作」写法（不拦发布，但会提示补写）
    import re as _re
    RE_DOING = _re.compile(r'生效|废止|失效|届满|到期|上调|提交|截止|开幕|计票|就职|审查|期限|上调')
    tips = []
    for e in evs:
        s0 = e.get('s') or ''
        w0 = sum(10.5 if ord(c) > 127 else 5.5 for c in s0)
        if w0 > 95:
            tips.append((e.get('d'), s0, '标签 %.0fpx，超过 95px 会被截断' % w0))
        elif _re.search(r'生效|废止|届满|期限', e.get('title') or '') and not RE_DOING.search(s0):
            tips.append((e.get('d'), s0, '规则类标签只写了名词，须补「生效/废止/届满」等动作'))
    if tips:
        print('\n[建议] %d 条标签可再明确：' % len(tips))
        for d, s0, msg in tips[:15]:
            print('  %s  %-16s %s' % (d, s0, msg))

    if bad:
        print('\n[未通过] %d 项问题：' % len(bad))
        for (d, t), msg, frm in bad[:30]:
            print('  %s %-40s %s（规则：%s）' % (d, (t or '')[:38], msg, frm))
        return 1
    print('\n[通过] 三项指标均合法且与规则一致。')
    return 0


def cmd_report(args):
    _h, _m, data = load(args.portal)
    evs = data['events']
    rows = []
    for e in evs:
        got = classify(e)
        rows.append(collections.OrderedDict([
            ('日期', e.get('d')),
            ('结束日', e.get('d2', '')),
            ('范畴', CAT_DEF.get(got['cat'], got['cat'])),
            ('议题', TOPIC_DEF.get(got['topic'], got['topic'])),
            ('主体', ACTOR_DEF.get(got['actor'], got['actor'])),
            ('标题', e.get('title')),
            ('短标签', e.get('s', '')),
            ('备注', e.get('note', '')),
        ]))
    if args.csv:
        with open(args.csv, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print('已写出 %s（%d 行）' % (args.csv, len(rows)))
        return 0

    by = collections.OrderedDict((k, []) for k in CAT_DEF)
    for r, e in zip(rows, evs):
        by[classify(e)['cat']].append(r)
    for cat, items in by.items():
        if not items:
            continue
        print('\n【%s】%s · %d 条' % (cat, CAT_DEF[cat], len(items)))
        for r in items[:8]:
            print('  %s  %-22s %s' % (r['日期'], r['标题'][:22], r['议题']))
        if len(items) > 8:
            print('  …… 其余 %d 条' % (len(items) - 8))
    return 0


def cmd_apply(args):
    html, m, data = load(args.portal)
    evs = data['events']
    n_cat = n_hol = 0
    changes = []
    for e in evs:
        got = classify(e)
        if not got.get('cat'):
            sys.exit('错误：无法归类 %s %s' % (e.get('d'), e.get('title')))
        touched = False
        for f in ('cat', 'topic', 'actor'):
            if e.get(f) != got[f]:
                e[f] = got[f]
                touched = True
        if e.pop('impact', None) is not None:
            touched = True
        if touched:
            n_cat += 1
            changes.append(('指标', e.get('d'), e.get('title'),
                            '%s/%s/%s' % (got['cat'], got['topic'], got['actor'])))
        if args.fix_holiday:
            d = fix_holiday(e)
            if d:
                n_hol += 1
                e.update(d)

    print('分类指标：%d 条中 %d 条更新' % (len(evs), n_cat))
    if args.fix_holiday:
        print('假日口径：%d 条更新' % n_hol)
    if args.verbose:
        for kind, d, t, info in changes:
            print('  %s %s %-38s %s' % (kind, d, (t or '')[:36], info))

    if args.dry_run:
        print('\n--dry-run：未写入 %s' % args.portal)
        return 0

    block = '\n' + json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    with open(args.portal, 'w', encoding='utf-8') as f:
        f.write(html[:m.start(2)] + block + html[m.end(2):])
    print('已写入 %s' % args.portal)
    return 0


def main():
    ap = argparse.ArgumentParser(description='大事日历分类与口径规范化')
    ap.add_argument('--portal', default=DEFAULT_PORTAL)
    sub = ap.add_subparsers(dest='cmd', required=True)

    c = sub.add_parser('check', help='体检：覆盖、取值、与规则一致性')
    c.set_defaults(func=cmd_check)

    r = sub.add_parser('report', help='按范畴打印分类结果，或导出 CSV')
    r.add_argument('--csv', help='导出 CSV 路径')
    r.set_defaults(func=cmd_report)

    a = sub.add_parser('apply', help='写入分类指标（幂等）')
    a.add_argument('--dry-run', action='store_true')
    a.add_argument('--fix-holiday', action='store_true', help='同时统一假日 title/note 口径')
    a.add_argument('--verbose', action='store_true')
    a.set_defaults(func=cmd_apply)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == '__main__':
    main()
