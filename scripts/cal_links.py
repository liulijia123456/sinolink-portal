#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
国金门户 · 大事日历来源链接
==========================

给 us-cal-data 的每条事件补 `links` 数组（最多 3 条），供展开卡渲染成可点击的来源。

链接来源优先级（高 → 低）：
  1. 联邦公报文件号 / 引证号——正文里已写明 `2026-06956` 或 `91 FR 18183` 的，
     直接拼 federalregister.gov 的稳定地址，最精确、最可核验；
  2. 正文里已写出的域名（`bea.gov/news/schedule`、`g20.org/events`）——原样转 https；
  3. 发布机构关键词——回落到该机构的官方日程页 / 新闻室，稳定不易失效；
  4. 全无来源的条目——按事项类型补一条「官方日程」（如假日→OPM、CPI→BLS）。

用法：
    python3 scripts/cal_links.py stats        # 覆盖情况与唯一 URL 清单
    python3 scripts/cal_links.py apply        # 写入 links（幂等）
    python3 scripts/cal_links.py check        # 校验：每条 1—3 个链接、协议合法

退出码：check 0 通过 / 1 有问题
"""

import argparse
import collections
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_PORTAL = os.path.join(ROOT, 'index.html')
BLOCK_RE = re.compile(
    r'(<script type="application/json" id="us-cal-data"[^>]*>)(.*?)(</script>)', re.S)
MAX_LINKS = 3

# ---------------------------------------------------------------- 机构 → 官方页

CR = 'https://www.federalregister.gov'
PUBLISHERS = [
    # 统计与货币
    (r'BLS|劳工统计局', 'BLS 发布日程', 'https://www.bls.gov/schedule/{year}/home.htm'),
    (r'BEA|经济分析局', 'BEA 发布日程', 'https://www.bea.gov/news/schedule'),
    (r'普查局零售|零售销售发布', '普查局零售日程', 'https://www.census.gov/retail/index.html'),
    (r'贸易差额|外贸统计|Census.*贸易', '普查局外贸数据', 'https://www.census.gov/foreign-trade/index.html'),
    (r'FOMC|美联储|Federal Reserve', '美联储日程', 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm'),
    # 作息
    (r'OPM|人事管理局|holidays\.ics', 'OPM 联邦假日', 'https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/'),
    (r'NYSE|纽交所|纽约证券交易所', 'NYSE 交易日历', 'https://www.nyse.com/markets/hours-calendars'),
    # 多边机制
    (r'IMF', 'IMF 会议', 'https://www.imf.org/en/meetings'),
    (r'世界银行|World Bank', '世行活动', 'https://www.worldbank.org/en/events'),
    (r'G20', 'G20 官网', 'https://g20.org/'),
    (r'APEC', 'APEC 官网', 'https://www.apec.org/'),
    (r'ASEAN|东盟', '东盟官网', 'https://asean.org/'),
    (r'UNFCCC|COP\d|气候公约', 'UNFCCC 官网', 'https://unfccc.int/'),
    (r'WEF|世界经济论坛|达沃斯', 'WEF 活动', 'https://www.weforum.org/events'),
    (r'慕尼黑安全会议|MSC', '慕安会官网', 'https://securityconference.org/en/'),
    # 美国政府
    (r'白宫|White House', '白宫简报室', 'https://www.whitehouse.gov/briefing-room/'),
    (r'国务院|State Department|State\.gov', '国务院', 'https://www.state.gov/'),
    (r'USTR|贸易代表', 'USTR', 'https://ustr.gov/'),
    (r'财政部|Treasury', '财政部', 'https://home.treasury.gov/'),
    (r'商务部|Commerce', '商务部', 'https://www.commerce.gov/'),
    (r'国会|congress', 'Congress.gov', 'https://www.congress.gov/'),
    (r'FEC|联邦选举委员会', 'FEC', 'https://www.fec.gov/'),
    (r'Ballotpedia', 'Ballotpedia', 'https://ballotpedia.org/'),
    # 独立监管机构
    (r'SEC|证券交易委员会', 'SEC 新闻室', 'https://www.sec.gov/newsroom'),
    (r'CFTC|商品期货', 'CFTC 新闻室', 'https://www.cftc.gov/PressRoom'),
    (r'FinCEN', 'FinCEN 新闻', 'https://www.fincen.gov/news'),
    (r'FDIC', 'FDIC 新闻', 'https://www.fdic.gov/news'),
    (r'OCC|货币监理', 'OCC 新闻', 'https://www.occ.treas.gov/news-issuances/news-releases.html'),
    (r'NCUA', 'NCUA 新闻', 'https://ncua.gov/newsroom'),
    (r'(?<!UN)FCC|联邦通信委员会', 'FCC 新闻', 'https://www.fcc.gov/news-events'),
    (r'NRC|核管理委员会', 'NRC 新闻', 'https://www.nrc.gov/reading-rm/doc-collections/news/'),
    (r'EPA|环保署', 'EPA 新闻', 'https://www.epa.gov/newsreleases'),
    (r'FDA|食品药品', 'FDA 新闻', 'https://www.fda.gov/news-events'),
    (r'CMS|医保服务中心', 'CMS 新闻室', 'https://www.cms.gov/newsroom'),
    (r'IRS|税务局', 'IRS 新闻室', 'https://www.irs.gov/newsroom'),
    (r'HHS|卫生部', 'HHS 新闻', 'https://www.hhs.gov/about/news/index.html'),
    (r'劳工部|Department of Labor', '劳工部新闻', 'https://www.dol.gov/newsroom'),
    (r'NHTSA', 'NHTSA 新闻', 'https://www.nhtsa.gov/press-releases'),
    (r'PHMSA', 'PHMSA 新闻', 'https://www.phmsa.dot.gov/newsroom'),
    (r'FERC', 'FERC 新闻', 'https://www.ferc.gov/news-events'),
    (r'SBA|小企业管理局', 'SBA', 'https://www.sba.gov/'),
    (r'USCIS', 'USCIS 新闻', 'https://www.uscis.gov/newsroom'),
    (r'DHS|国土安全', 'DHS 新闻', 'https://www.dhs.gov/news-releases'),
    (r'APHIS|动植物卫生', 'APHIS', 'https://www.aphis.usda.gov/aphis/newsroom'),
    (r'MARAD|海事管理局', 'MARAD', 'https://www.maritime.dot.gov/'),
    (r'ITAR|军品清单', '国务院 DDTC', 'https://www.pmddtc.state.gov/'),
    # 外国与媒体
    (r'中国商务部|商务部.*磋商|MOFCOM', '中国商务部', 'http://www.mofcom.gov.cn/'),
    (r'新华社|新华网', '新华网', 'http://www.news.cn/'),
    (r'央视|中央广播电视总台|CCTV', '央视新闻', 'https://news.cctv.com/'),
    (r'央广网|中国之声', '央广网', 'https://www.cnr.cn/'),
    (r'人民网', '人民网', 'http://www.people.com.cn/'),
    (r'中国外交部|外交部', '中国外交部', 'https://www.mfa.gov.cn/'),
    (r'印度外交部|MEA', '印度外交部', 'https://www.mea.gov.in/'),
    (r'菲律宾|PCO|DFA', '菲总统府', 'https://pco.gov.ph/'),
    (r'美联社|AP\b', '美联社', 'https://apnews.com/'),
]

# 没有来源、也匹配不到机构时，按事项类型兜底
FALLBACK_BY_TITLE = [
    (r'CPI|PPI|非农|进出口价格|就业成本|薪酬成本|ECI', 'BLS 发布日程', 'https://www.bls.gov/schedule/{year}/home.htm'),
    (r'PCE|GDP|国际收支|国际交易', 'BEA 发布日程', 'https://www.bea.gov/news/schedule'),
    (r'零售', '普查局零售日程', 'https://www.census.gov/retail/index.html'),
    (r'贸易差额', '普查局外贸数据', 'https://www.census.gov/foreign-trade/index.html'),
    (r'FOMC|美联储', '美联储日程', 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm'),
    (r'联邦假日|冬令时|夏令时', 'OPM 联邦假日', 'https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/'),
    (r'中期选举|大选|选举人|国会|就职', 'Congress.gov', 'https://www.congress.gov/'),
    (r'拨款', '国会拨款法案', 'https://www.congress.gov/'),
    (r'G20', 'G20 官网', 'https://g20.org/'),
    (r'APEC', 'APEC 官网', 'https://www.apec.org/'),
    (r'东盟', '东盟官网', 'https://asean.org/'),
    (r'IMF|世界银行', 'IMF 会议', 'https://www.imf.org/en/meetings'),
    (r'COP\d', 'UNFCCC 官网', 'https://unfccc.int/'),
    (r'慕尼黑', '慕安会官网', 'https://securityconference.org/en/'),
    (r'达沃斯', 'WEF 活动', 'https://www.weforum.org/events'),
    (r'以色列', '以色列政府', 'https://www.gov.il/en'),
    (r'俄乌|乌克兰', '国务院', 'https://www.state.gov/'),
    (r'万斯|副总统', '白宫简报室', 'https://www.whitehouse.gov/briefing-room/'),
    (r'NDAA|国防授权', 'Congress.gov', 'https://www.congress.gov/'),
]


def year_of(ev):
    return (ev.get('d') or '2026')[:4]


def note_source(ev):
    """取出 note 尾部的来源串（没有则空串）。"""
    m = re.search(r'来源[:：]\s*(.+)$', ev.get('note') or '')
    return m.group(1).strip() if m else ''


def fr_links(text):
    """联邦公报：文件号优先，其次引证号。"""
    out = []
    for doc in re.findall(r'\b(20\d{2}-\d{4,5})\b', text)[:3]:
        out.append(('联邦公报 ' + doc, '%s/d/%s' % (CR, doc)))
    if not out:
        for vol, page in re.findall(r'(\d{2,3})\s*FR\s*(\d+)', text)[:3]:
            out.append(('联邦公报 %s FR %s' % (vol, page), '%s/citation/%s-FR-%s' % (CR, vol, page)))
    return out


CANON_HOST = {
    'bea.gov': 'www.bea.gov', 'census.gov': 'www.census.gov', 'bls.gov': 'www.bls.gov',
    'federalreserve.gov': 'www.federalreserve.gov', 'opm.gov': 'www.opm.gov',
    'nyse.com': 'www.nyse.com', 'federalregister.gov': 'www.federalregister.gov',
}


def explicit_domain(text):
    """正文里已写出域名的，转成链接；无路径或明显坏路径的丢弃，交给机构表回落。"""
    out = []
    for m in re.findall(r'\b((?:[a-z0-9-]+\.)+(?:gov|org|com|net|int)(?:/[^\s，、）)]*)?)', text):
        if m.startswith('www.'):
            m = m[4:]
        host, _, path = m.partition('/')
        host = CANON_HOST.get(host, host)
        if not path:                    # 只有域名，没有具体页面
            continue
        if path in ('retail',):
            path = 'retail/index.html'
        if 'bls.gov/schedule/' in host + '/' + path and not path.endswith('.htm'):
            continue                     # BLS 月份页必须以 .htm 结尾
        out.append((host[4:] if host.startswith('www.') else host, 'https://' + host + '/' + path))
    return out[:MAX_LINKS]


# 人工回填的精确链接：按 (日期, 标题) 命中后直接采用，规则不再覆盖。
# 用于「已找到原文、且原文不是机构首页」的条目——回填时把 URL 与出处日期写进标签。
OVERRIDES = {
    # 2027-01-02 日更批次：
    #   众议院能源与商业委员会 2026-12-29 新闻稿（一手）——2027-02-09 AI 企业领袖听证与证人名单。
    ('2027-02-09', '众议院能源与商业委员会 AI 企业领袖听证'): [
        ('众议院能源与商业委员会（民主党）2026-12-29 新闻稿（Pallone Announces February 9 Hearing with AI CEOs）',
         'https://democrats-energycommerce.house.gov/media/press-releases/pallone-announces-february-9-hearing-ai-ceos'),
    ],
    #   乌克兰 TPS 自动延期（联邦公报 2026-26671，2027-01-04 刊发）：一手公告页与引证页。
    ('2027-04-19', '乌克兰临时保护身份（TPS）自动延期届满'): [
        ('联邦公报 2026-26671（Extension of Ukraine Designation for Temporary Protected Status，92 FR 88261）',
         'https://www.federalregister.gov/d/2026-26671'),
        ('联邦公报引证 92 FR 88261',
         'https://www.federalregister.gov/citation/92-FR-88261'),
    ],
    # 2027-01-01 日更批次：12-30 白宫精炼铜 232 公告（15% 自 2027-01-01、30% 自 2028-01-01）
    # 与 AGOA 延期公告（AGOA 免税待遇、区域服装、第三国面料延至 2028-12-31）。
    ('2027-01-01', '232 条款精炼铜关税生效'): [
        ('白宫 2026-12-30 公告（Further Strengthening Actions Taken to Adjust Imports of Copper into the United States）',
         'https://www.whitehouse.gov/presidential-actions/2026/12/further-strengthening-actions-taken-to-adjust-imports-of-copper-into-the-united-states/'),
        ('白宫 2026-12-30 事实清单（Protecting the American Copper Refining Industry）',
         'https://www.whitehouse.gov/fact-sheets/2026/12/fact-sheet-president-donald-j-trump-addresses-national-security-risks-by-protecting-the-american-copper-refining-industry/'),
        ('新华社 2026-12-30（对精炼铜加征 15% 关税，2028 年升至 30%）',
         'https://world.people.com.cn/n1/2026/1231/c1002-40861534.html'),
    ],
    ('2028-01-01', '232 条款精炼铜关税上调至 30%'): [
        ('白宫 2026-12-30 公告（精炼铜关税 2028-01-01 起由 15% 提高至 30%）',
         'https://www.whitehouse.gov/presidential-actions/2026/12/further-strengthening-actions-taken-to-adjust-imports-of-copper-into-the-united-states/'),
        ('白宫 2026-12-30 事实清单（Protecting the American Copper Refining Industry）',
         'https://www.whitehouse.gov/fact-sheets/2026/12/fact-sheet-president-donald-j-trump-addresses-national-security-risks-by-protecting-the-american-copper-refining-industry/'),
    ],
    ('2028-12-31', '《非洲增长与机遇法案》（AGOA）免税待遇届满（延期后）'): [
        ('白宫 2026-12-30 公告（AGOA 免税待遇、区域服装与第三国面料延至 2028-12-31）',
         'https://www.whitehouse.gov/presidential-actions/2026/12/to-take-certain-actions-under-the-african-growth-and-opportunity-act-and-for-other-purposes/'),
        ('公法 119-103 第 2008 条（AGOA 延期条款，congress.gov）',
         'https://www.congress.gov/119/plaws/publ103/PLAW-119publ103.htm'),
    ],
    ('2026-12-28', '美军对古巴哈瓦那港实施精确打击'): [
        ('白宫 2026-12-28 事实清单（古巴无人机与导弹威胁）',
         'https://www.whitehouse.gov/fact-sheets/2026/12/fact-sheet-president-trump-takes-decisive-action-to-eliminate-cubas-drone-and-missile-threat-to-the-american-homeland/'),
        ('新华社 2026-12-28（特朗普宣布对古巴精确打击）',
         'https://www.news.cn/world/20261229/b647a7b0c6194115ab8321eb38443ac5/c.html'),
        ('央视新闻 2026-12-28（古巴谴责与伤亡情况）',
         'https://tv.cctv.com/2026/12/28/VIDE4cVhFhCRLL2LkIzDkwIY261228.shtml'),
    ],
    # 2026-12-30 批次：俄乌新年停火（新华社 + 央视 + 中央社）、S. 6088 自动生效（congress.gov +
    # 众院书记官 Roll 382 + 央广网）、12-30 联邦公报预阅两项规则（IRS 特朗普账户、OCC 银行申诉）。
    ('2026-12-31', '俄乌新年停火生效（阿布扎比协议）'): [
        ('新华社 2026-12-29（梅金斯基确认 700 对 700 换俘、特朗普宣布新年停火）',
         'https://www.news.cn/world/20261230/a1c1631e9ba448cbb3ae56cfa52d2e7a/c.html'),
        ('央视新闻 2026-12-29（特朗普宣布 1400 名战俘与新年停火安排）',
         'https://ysxw.cctv.cn/article.html?item_id=13395661902006264742'),
        ('中央社 2026-12-30（特朗普称俄乌将换俘并呼吁遵守新年停火）',
         'https://www.cna.com.tw/news/aopl/202612300002.aspx'),
    ],
    ('2027-01-01', '《2026 年出口管制现代化法案》（S. 6088）自动生效'): [
        ('S. 6088 立法进程（参院 12-20 一致同意、众院 12-21 通过，congress.gov）',
         'https://www.congress.gov/bill/119th-congress/senate-bill/6088'),
        ('美国众议院书记官办公室 Roll 382（2026-12-21，331—0）',
         'https://clerk.house.gov/evs/2026/roll382.xml'),
        ('央广网 2026-12-28（特朗普称不会签署、允许法案继续推进）',
         'https://www.cnr.cn/newscenter/sq/20261228/t20261228_527918210.shtml'),
    ],
    ('2027-03-01', 'IRS 特朗普账户出资试点最终规则生效'): [
        ('联邦公报 2026-26575（TD 10062，2026-12-30 刊发，明定 2027-03-01 生效）',
         'https://www.federalregister.gov/d/2026-26575'),
    ],
    ('2027-03-01', 'OCC 银行申诉程序最终规则生效'): [
        ('联邦公报 2026-26516（OCC-2026-0001，2026-12-30 刊发，明定 2027-03-01 生效）',
         'https://www.federalregister.gov/d/2026-26516'),
    ],
    # 2026-12-31 批次：12-30 白宫签署 103 项法案（含 S. 5985 EXIM 重新授权、S. 1353 FISA 第 702 条延期）。
    ('2027-02-13', 'FISA 第 702 条延期生效条件期限'): [
        ('S. 1353 登记文本 § 2(c)（45 日生效条件，congress.gov）',
         'https://www.congress.gov/119/bills/s1353/BILLS-119s1353enr.htm'),
        ('白宫 2026-12-30 签署声明（103 项法案，含 S. 1353）',
         'https://www.whitehouse.gov/briefings-statements/2026/12/president-trump-signed-103-congressional-bills-into-law-and-issued-3-vetoes/'),
        ('S. 1353 立法进程（congress.gov）',
         'https://www.congress.gov/bill/119th-congress/senate-bill/1353'),
    ],
    ('2027-06-17', 'FISA 第 702 条授权届满（延期后）'): [
        ('S. 1353 登记文本 § 2（将 FISA 第 403(b) 条废止日改为 2027-06-17，congress.gov）',
         'https://www.congress.gov/119/bills/s1353/BILLS-119s1353enr.htm'),
        ('白宫 2026-12-30 签署声明（103 项法案，含 S. 1353）',
         'https://www.whitehouse.gov/briefings-statements/2026/12/president-trump-signed-103-congressional-bills-into-law-and-issued-3-vetoes/'),
        ('美国参议院书记官 Record Vote 339（2026-12-20，73—25）',
         'https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00339.htm'),
    ],
    ('2031-12-31', 'EXIM 出口信贷授权与 CTEP 计划届满（延期后）'): [
        ('S. 5985 登记文本 § 101、§ 201(a)（授权延至 2031，congress.gov）',
         'https://www.congress.gov/119/bills/s5985/BILLS-119s5985enr.htm'),
        ('白宫 2026-12-30 签署声明（103 项法案，含 S. 5985）',
         'https://www.whitehouse.gov/briefings-statements/2026/12/president-trump-signed-103-congressional-bills-into-law-and-issued-3-vetoes/'),
        ('S. 5985 立法进程（congress.gov，2026-12-30 签署）',
         'https://www.congress.gov/bill/119th-congress/senate-bill/5985'),
    ],
    ('2027-01-27', 'PHMSA 危险材料国际标准协调规则生效'): [
        ('联邦公报 2026-26340（91 FR 86744）', 'https://www.federalregister.gov/d/2026-26340'),
    ],
    ('2027-01-27', 'PBGC 福利超付追偿规则修订生效'): [
        ('联邦公报 2026-26344（91 FR 86020）', 'https://www.federalregister.gov/d/2026-26344'),
    ],
    ('2027-02-26', 'FCC 限制非互惠经济体测试实验室与认证机构规则生效'): [
        ('联邦公报 2026-26331（91 FR 86069）', 'https://www.federalregister.gov/d/2026-26331'),
        ('FCC 报告与命令（FCC 26-73，ET 24-136）', 'https://www.fcc.gov/document/third-ea-integrity-ro'),
    ],
    ('2027-03-24', '白领岗位外迁总统备忘录联邦采购评估期限'): [
        ('白宫 2026-12-24 总统备忘录（Protecting American Workers from the Corporate Offshoring of White-Collar Jobs）',
         'https://www.whitehouse.gov/presidential-actions/2026/12/protecting-american-workers-from-the-corporate-offshoring-of-white-collar-jobs/'),
    ],
    ('2026-12-24', '联邦行政机构 12 月 24 日关闭（圣诞前夜）'): [
        ('联邦公报 2026-25792（91 FR 83711，行政令 14444）', 'https://www.federalregister.gov/d/2026-25792'),
    ],
    ('2027-01-01', '美国对尼加拉瓜 301 关税税率上调生效'): [
        ('联邦公报 2025-23892（90 FR 60850）', 'https://www.federalregister.gov/d/2025-23892'),
        ('USTR 2025-12-10 声明', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2025/december/ustr-section-301-action-nicaraguas-acts-policies-and-practices-relating-labor-rights-human-rights'),
    ],
    ('2026-11-10', '美方斡旋的俄乌工作层级会谈（阿布扎比）'): [
        ('新华网 11-11', 'https://app.xinhuanet.com/news/article.html?articleId=20261111fb7fddb9800143049a87e50522c9b217'),
        ('央广网 11-11', 'https://www.cnr.cn/china/news/20261111/t20261111_527868594.shtml'),
        ('央视新闻 11-10', 'https://ysxw.cctv.cn/article.html?item_id=7107679433075922306'),
    ],
    ('2026-11-19', 'BIS 远程访问先进半导体规则生效'): [
        ('联邦公报 2026-23529', 'https://www.federalregister.gov/d/2026-23529'),
        ('BIS 新闻稿 11-16', 'https://www.bis.gov/press-release/bis-issues-rule-addressing-remote-access-american-super-intelligence-technology'),
        ('规则原文（RIN 0694-AK50）', 'https://www.bis.gov/media/documents/rin-0694-ak50.pdf'),
    ],
    ('2027-01-19', 'HHS HIPAA 隐私规则修订生效'): [
        ('联邦公报 2026-23429', 'https://www.federalregister.gov/d/2026-23429'),
        ('HHS 事实清单 11-16', 'https://www.hhs.gov/hipaa/for-professionals/privacy/changes-support-coordinated-care-individual-engagement-reduce-regulatory-burdens-final-rule.html'),
        ('HHS 新闻稿 11-16', 'https://www.hhs.gov/press-room/hhs-issues-new-final-rule-modernize-hipaa-privacy-rule-support-coordinated-care-individual-engagement-reduce-regulatory-burdens.html'),
    ],
    ('2027-01-19', 'IRS 退休计划自动加入规则生效'): [
        ('联邦公报 2026-23530', 'https://www.federalregister.gov/d/2026-23530'),
    ],
    ('2026-11-13', '中美贸易理事会首次会议'): [
        ('商务部新闻发言人栏目', 'https://www.mofcom.gov.cn/xwfb/xwfyrth/'),
    ],
    ('2026-12-31', 'EXIM 出口信贷授权与 CTEP 计划届满'): [
        ('众议员冈萨雷斯办公室新闻稿（重新授权条款已纳入 FY27 NDAA）', 'https://gonzalez.house.gov/media/press-releases/congressman-vicente-gonzalez-introduces-bill-increase-capital-small-businesses'),
        ('H.R. 8800 立法进程（FY27 国防授权法，congress.gov）', 'https://www.congress.gov/bill/119th-congress/house-bill/8800'),
    ],
    ('2026-12-14', 'G20 领导人峰会'): [
        ('G20 官网（美国主席国）', 'https://g20.org/'),
        ('政治报 11-18（多拉尔筹备通报）', 'https://www.politico.com/news/2026/11/18/florida-g20-doral-prep-traffic-protests-trump-01173712'),
        ('阿纳多卢通讯社 11-22（领导人出席表态）', 'https://aa.com.tr/en/americas/trump-says-all-the-top-20-leaders-will-attend-next-months-g20-summit-in-florida/4132632'),
    ],
    ('2026-11-29', '西班牙议会选举'): [
        ('西班牙国家公报 皇家法令 806/2026', 'https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-20742'),
        ('新华社 11-12（选举与罢工背景）', 'https://world.people.com.cn/n1/2026/1112/c1002-40832555.html'),
    ],
    ('2027-01-18', '达沃斯世界经济论坛年会'): [
        ('世界经济论坛 2027 年会页（18—22 日、主题）', 'https://events.weforum.org/en/events/world-economic-forum-annual-meeting-2027/home'),
        ('WEF 活动总表', 'https://www.weforum.org/events'),
    ],
    ('2027-02-12', '第 63 届慕尼黑安全会议'): [
        ('慕安会 2027 会前公告（12—14 日、会场）', 'https://securityconference.org/en/news/full/3-months-to-go-munich-security-conference-2027'),
        ('慕安会官网', 'https://securityconference.org/en/'),
    ],
    ('2026-12-12', '路易斯安那第 5、第 6 选区联邦众议院决选'): [
        ('路易斯安那州务卿选举日期页（2026-12-12 联邦众议员开放式决选）',
         'https://www.sos.la.gov/elections-voting/election-dates'),
        ('路易斯安那州 2026 年选举日历（sos.la.gov）',
         'https://www.sos.la.gov/media/p31j4zkc/elections-calendar-2026.pdf'),
        ('Ballotpedia 2026 年路易斯安那联邦众议院选举',
         'https://ballotpedia.org/United_States_House_of_Representatives_elections_in_Louisiana,_2026'),
    ],
    ('2026-12-01', '参议院民主党领袖选举'): [
        ('The Hill 11-21（逐人表态统计 15:5）', 'https://thehill.com/homenews/senate/6235600-van-hollen-schumer-senate-race'),
        ('ABC News 刊美联社电 11-21（选情与 12-01 投票）', 'https://abcnews.com/Politics/wireStory/democrats-swept-senate-promised-change-leadership-vote-testing-138342385'),
        ('路透社 11-22（55 人投票与 28 票门槛，经 Internazionale 转载）', 'https://www.internazionale.it/ultime-notizie-reuters/2026/11/22/schumer-led-democrats-to-big-senate-win-now-some-say-they-need-a-new-leader'),
    ],
    ('2026-12-11', '联邦政府拨款截止日'): [
        ('众议院拨款委员会 2026-12-09 新闻稿（众院通过 CR）', 'https://appropriations.house.gov/news/press-releases/house-passes-bill-keep-government-open-enact-milcon-va-and-leg-branch'),
        ('H.R.1520 立法进程（众院修正案与参院终结辩论动议）', 'https://www.congress.gov/bill/119th-congress/house-bill/1520'),
        ('公法 119-103 全文（govinfo）', 'https://www.govinfo.gov/content/pkg/PLAW-119publ103/pdf/PLAW-119publ103.pdf'),
    ],
    ('2026-12-06', '美股 23/5 延长交易时段启动'): [
        ('联邦公报 2026-07259（SEC 批准令，91 FR 20222）',
         'https://www.federalregister.gov/d/2026-07259'),
        ('联邦公报 2026-24709（NYSE Arca 隔夜时段安排，91 FR 80040）',
         'https://www.federalregister.gov/d/2026-24709'),
    ],
    ('2026-11-19', '中美元首双边会晤（深圳）'): [
        ('中国外交部通稿 11-19', 'https://www.mfa.gov.cn/zyxw/202611/t20261119_12062924.shtml'),
        ('中国外交部英文通稿 11-19', 'https://www.mfa.gov.cn/eng/xw/zyxw/202611/t20261119_12063139.html'),
        ('人民网转新华社 11-19', 'https://cpc.people.com.cn/n1/2026/1119/c64094-40837158.html'),
    ],
    ('2026-11-19', '美中俄三方领导人会晤（深圳）'): [
        ('中国外交部通稿 11-19', 'https://www.mfa.gov.cn/eng/xw/zyxw/202611/t20261119_12063266.html'),
        ('新华社《和平宣言》全文 11-19', 'https://www.news.cn/politics/leaders/20261119/52ee3a20593f4b3db7642db2a7ece1a7/c.html'),
        ('王毅介绍会晤情况 11-19', 'https://www.mfa.gov.cn/wjbzhd/202611/t20261120_12063432.shtml'),
    ],
    ('2027-01-03', '第 120 届国会开幕'): [
        ('《宪法》第二十修正案（Constitution Annotated）', 'https://constitution.congress.gov/browse/amendment-20/'),
    ],
    ('2027-03-17', 'FISA 第 702 条既有监控授权届满'): [
        ('美国参议院书记官 Record Vote 339（2026-12-20，S. 1353 六个月延期 73—25）', 'https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00339.htm'),
        ('S. 1353 立法进程（congress.gov，12-20 参院通过众院修正案）', 'https://www.congress.gov/bill/119th-congress/senate-bill/1353'),
        ('美联社 2026-12-20（两院通过六个月延期送总统）', 'https://apnews.com/article/congreso-espionaje-vigilancia-ley-fisa-21cc87e73bf8da13702927a30f9beadb'),
    ],
    ('2027-01-10', '中美关税休战延期期满'): [
        ('联邦公报 91 FR 72608（造船 301 暂停延至 2027-01-09）', 'https://www.federalregister.gov/citation/91-FR-72608'),
        ('联邦公报 91 FR 72610（178 项豁免延至 2027-01-09）', 'https://www.federalregister.gov/citation/91-FR-72610'),
        ('路透社 2026-12-10（特朗普称将延长休战）', 'https://www.reuters.com/world/china/trump-says-us-will-extend-trade-truce-with-china-2026-12-10'),
    ],
    ('2026-11-23', '中美农业工作组首次会议（北京）'): [
        ('商务部 11-25 日常新闻发布', 'https://www.mofcom.gov.cn/xwfb/rcxwfb/art/2026/art_6e6ac6c48c544802b6f2b68e4ef07522.html'),
        ('央视新闻 11-25（会期与议题）', 'https://ysxw.cctv.cn/article.html?item_id=8398948507474955782&channelId=1215'),
    ],
    ('2026-12-11', 'HUD 混合身份住房规则被法院禁令暂缓生效'): [
        ('美联社 2026-12-11（引墨菲法官裁定原文）',
         'https://apnews.com/article/trump-administration-housing-lawsuit-mixed-status-649de21f693534fa7839eb653e5d8b6f'),
        ('华盛顿邮报 2026-12-11（禁令与诉讼背景）',
         'https://www.washingtonpost.com/politics/2026/12/11/trump-administration-housing-lawsuit-mixed-status/c7336cde-f5d0-11f1-86fa-1c77a3d526b5_story.html'),
    ],
    ('2026-12-12', 'H.R.1520 持续拨款法签署成法'): [
        ('白宫 2026-12-12 签署声明',
         'https://www.whitehouse.gov/briefings-statements/2026/12/congressional-bill-h-r-1520-signed-into-law/'),
        ('H.R.1520 立法进程（congress.gov）',
         'https://www.congress.gov/bill/119th-congress/house-bill/1520'),
    ],
    # 待定面板条目（键用 pending 的 from 日期）
    ('2026-11-15', '2027 年北约领导人峰会（已取消）'): [
        ('北约官网', 'https://www.nato.int/'),
        ('美联社 2026-11-15（取消 2027 年峰会与缩减部长会）', 'https://apnews.com/'),
    ],
    ('2027-01-01', 'APEC 2027 领导人会议周（越南富国岛）'): [
        ('APEC 2027 官网会议日历（领导人会议周列 11 月待确认）', 'https://apec2027.vn/en/meeting-calendar'),
        ('APEC 官网', 'https://www.apec.org/'),
        ('新华网（11-19 主办权移交）', 'http://www.news.cn/'),
    ],
    ('2026-12-14', '《2026 年农业、食品与国家安全法》参院表决'): [
        ('H.R. 11270 农业法案立法进程（congress.gov）',
         'https://www.congress.gov/bill/119th-congress/house-bill/11270'),
        ('美国参议院每日新闻（12-11 院会与 12-14 表决安排）', 'https://www.dailypress.senate.gov/'),
    ],
    ('2026-11-25', '301 条款产能过剩关税落地'): [
        ('USTR 11-25 新闻稿（14 个经济体裁定与拟征税率）', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2026/november/ustr-makes-determinations-and-proposes-actions-14-section-301-investigations-relating-structural'),
        ('USTR 301 结构产能过剩调查页', 'https://ustr.gov/trade-topics/enforcement/section-301-investigations/section-301-structural-excess-capacity-and-production-manufacturing-sectors'),
    ],
    ('2027-01-01', '终止卢旺达与南非 AGOA 优惠待遇生效'): [
        ('USTR 11-02 声明（终止自 2027-01-01 生效）', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2026/november/ambassador-greer-issues-statement-president-trumps-intent-terminate-rwanda-and-south-africa-agoa'),
    ],
    ('2027-01-09', '301 条款造船等行业关税暂停届满'): [
        ('联邦公报 91 FR 72608', 'https://www.federalregister.gov/citation/91-FR-72608'),
    ],
    ('2027-01-09', '对华 178 项 301 关税豁免期满'): [
        ('联邦公报 91 FR 72610', 'https://www.federalregister.gov/citation/91-FR-72610'),
    ],
    ('2027-04-12', 'IMF / 世界银行 2027 年春季会议'): [
        ('世界银行集团执行董事办公室（2027 春季会议 4-12 至 4-18）', 'https://www.worldbank.org/en/about/leadership/directors/eds01/events-travel'),
    ],
    ('2026-11-01', '中美对等降税清单落地'): [
        ('商务部 12-24 新闻发言人谈话（确认联合安排延期，未提清单实施）', 'https://www.mofcom.gov.cn/xwfb/xwfyrth/art/2026/art_ea05399281f4491ca83e45098ee11663.html'),
        ('商务部 11-26 例行新闻发布会（301 拟议措施已豁免清单产品）', 'https://www.mofcom.gov.cn/xwfbzt/2026/swbzklxxwfbh2026n11y26r/index.html'),
        ('USTR 11-25 新闻稿（拟议措施与豁免安排）', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2026/november/ustr-makes-determinations-and-proposes-actions-14-section-301-investigations-relating-structural'),
    ],
    ('2026-11-01', '美印贸易协议签署'): [
        ('USTR 11-25 新闻稿（印度 25%，签约则 17%）', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2026/november/ustr-makes-determinations-and-proposes-actions-14-section-301-investigations-relating-structural'),
        ('USTR 301 结构产能过剩调查页', 'https://ustr.gov/trade-topics/enforcement/section-301-investigations/section-301-structural-excess-capacity-and-production-manufacturing-sectors'),
    ],
    ('2026-11-09', '2027 财年国防授权法（NDAA）跛脚鸭会期表决'): [
        ('H.R. 8800 立法进程（众院 07-22 通过、09-14 送参院）', 'https://www.congress.gov/bill/119th-congress/house-bill/8800'),
        ('S. 4784 立法进程（07-27 推进动议）', 'https://www.congress.gov/bill/119th-congress/senate-bill/4784'),
    ],
    ('2026-11-15', '2027 财年拨款与新一轮临时拨款'): [
        ('央视新闻 12-01（仅剩 11 天窗口期、白宫要求 CR 延至 2027-03-31）', 'https://news.cctv.com/2026/12/01/ARTIVZz446xHm4IBZzES9Qfq261201.shtml'),
        ('国会 H.R.6500 立法进程（现行 CR 至 2026-12-11）', 'https://www.congress.gov/bill/119th-congress/house-bill/6500'),
    ],
    ('2026-12-03', '《2026 年两党美国可负担性与就业法》签署成法'): [
        ('公法 119-155 登记文本（govinfo）', 'https://www.govinfo.gov/content/pkg/BILLS-119hr2347enr/html/BILLS-119hr2347enr.htm'),
        ('众议院书记官表决记录第 332 号（12-01 249-176）', 'https://clerk.house.gov/evs/2026/roll332.xml'),
        ('央视新闻 12-03（签署与主要内容）', 'https://news.cctv.com/2026/12/03/ARTIzM1HTe5XLzxPc4rSQGv4261203.shtml'),
    ],
    # 2026-12-12 批次：白宫备忘录与新一轮拨款截止日，规则兜底只给机构首页，钉死原文。
    ('2027-01-10', 'NSPM-19 联邦网络资产清点期限'): [
        ('白宫 NSPM-19 全文（2026-12-11）', 'https://www.whitehouse.gov/presidential-actions/2026/12/national-security-presidential-memorandum-nspm-19/'),
    ],
    ('2027-03-19', '联邦政府拨款截止日'): [
        ('H.R.1520 立法进程（参院 12-11 通过）', 'https://www.congress.gov/bill/119th-congress/house-bill/1520'),
        ('众议院拨款委员会 12-09 新闻稿（众院通过 CR）', 'https://appropriations.house.gov/news/press-releases/house-passes-bill-keep-government-open-enact-milcon-va-and-leg-branch'),
        ('公法 119-103 全文（govinfo）', 'https://www.govinfo.gov/content/pkg/PLAW-119publ103/pdf/PLAW-119publ103.pdf'),
    ],
    # 2026-12-15 批次：G20 场边美越/美印贸易协定谈判实质完成，钉死白宫与 USTR 原文。
    ('2026-12-14', '美越宣布互惠贸易协定谈判实质完成'): [
        ('白宫事实清单（2026-12-14）', 'https://www.whitehouse.gov/fact-sheets/2026/12/fact-sheet-president-donald-j-trump-bolsters-united-states-economic-relationship-with-vietnam-in-historic-trade-deal-strengthening-american-workers/'),
        ('白宫美越联合声明（2026-12-14）', 'https://www.whitehouse.gov/briefings-statements/2026/12/joint-statement-on-an-agreement-between-the-united-states-of-america-and-the-socialist-republic-of-viet-nam-on-reciprocal-fair-and-balanced-trade/'),
    ],
    ('2026-12-14', '美印宣布临时双边贸易协定谈判实质完成'): [
        ('USTR 格里尔声明（2026-12-14）', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2026/december/ambassador-greer-issues-statement-us-india-bilateral-trade-agreement'),
        ('美印临时双边贸易协定联合声明（USTR PDF，2026-12-14）', 'https://ustr.gov/sites/default/files/files/Press/Releases/2026/JS%20on%20Interim%20BTA%2012.14.2026.pdf'),
    ],
    # 2026-12-19 批次：美哥贸易协定框架联合声明（钉死白宫原文）。
    ('2026-12-16', '美哥发表互惠贸易协定框架联合声明'): [
        ('白宫美哥互惠贸易协定框架联合声明（2026-12-16）', 'https://www.whitehouse.gov/briefings-statements/2026/12/joint-statement-on-framework-for-united-states-colombia-agreement-on-reciprocal-trade/'),
    ],
    # 2026-12-19 批次：待定面板——已结项移除两条，精化四条（链接钉死，防规则重算降级），新增三条。
    ('2027-01-01', 'APEC 2027 领导人会议周（越南富国岛）'): [
        ('APEC 2027 官网会议日历（领导人会议周列 11 月待确认）', 'https://apec2027.vn/en/meeting-calendar'),
        ('APEC 官网', 'https://www.apec.org/'),
        ('新华网（11-19 主办权移交）', 'http://www.news.cn/'),
    ],
    ('2026-12-16', '美加汽车与钢铁 50% 关税上调'): [
        ('CTV 新闻 2026-12-09（美驻加大使称实施可能性高）', 'https://www.ctvnews.ca/world/trumps-tariffs/article/high-probability-us-ambassador-says-increased-auto-tariffs-are-coming-in-january'),
        ('商务部转引路透社 2026-12-15（卡尼称不签不平等协议）', 'https://co.mofcom.gov.cn/jmxw/art/2026/art_dcfc94f6bb0e46a28b311f7c8e4db484.html'),
    ],
    ('2026-11-01', '中美对等降税清单落地'): [
        ('商务部 12-24 新闻发言人谈话（确认联合安排延期，未提清单实施）', 'https://www.mofcom.gov.cn/xwfb/xwfyrth/art/2026/art_ea05399281f4491ca83e45098ee11663.html'),
        ('商务部 11-26 例行新闻发布会（301 拟议措施已豁免清单产品）', 'https://www.mofcom.gov.cn/xwfbzt/2026/swbzklxxwfbh2026n11y26r/index.html'),
        ('USTR 11-25 新闻稿（拟议措施与豁免安排）', 'https://ustr.gov/about/policy-offices/press-office/press-releases/2026/november/ustr-makes-determinations-and-proposes-actions-14-section-301-investigations-relating-structural'),
    ],
    ('2026-11-15', '中美 AI 政府间对话（第二轮）'): [
        ('APEC 官网', 'https://www.apec.org/'),
        ('白宫简报室', 'https://www.whitehouse.gov/briefing-room/'),
        ('财政部', 'https://home.treasury.gov/'),
    ],
    ('2026-11-05', 'EXIM 重新授权立法进程'): [
        ('S. 5985 立法进程（12-16 两院通过、12-18 呈递总统）', 'https://www.congress.gov/bill/119th-congress/senate-bill/5985'),
        ('白宫总统行动（签署记录）', 'https://www.whitehouse.gov/presidential-actions/'),
    ],
    ('2026-12-18', '《2026 年农业、食品与国家安全法》签署成法'): [
        ('美国参议院期刊新闻画廊 12-18 院会日志（H.R. 11270 88—9 通过）', 'https://www.periodicalpress.senate.gov/'),
        ('H.R. 11270 立法进程（congress.gov）', 'https://www.congress.gov/bill/119th-congress/house-bill/11270'),
        ('路透社 2026-12-18（参院 88—9 通过并送总统，雅虎财经转载）', 'https://www.yahoo.com/news/politics/articles/us-senate-passes-farm-bill-155743843.html'),
    ],
    ('2026-12-18', 'CBP 开放小额进口商 IEEPA 关税退税系统'): [
        ('路透社 2026-12-18（政府同意 60 日内向小进口商开放退税系统，雅虎财经转载）', 'https://finance.yahoo.com/economy/policy/articles/us-agrees-extend-trump-tariff-201338578.html'),
    ],
    ('2026-12-16', '美哥互惠贸易协定签署生效'): [
        ('白宫美哥互惠贸易协定框架联合声明（2026-12-16）', 'https://www.whitehouse.gov/briefings-statements/2026/12/joint-statement-on-framework-for-united-states-colombia-agreement-on-reciprocal-trade/'),
    ],
    # 2026-12-20 批次：众院芯片法案表决（院会周表 + Politico 现场报道）、特埃海湖庄园会晤（Axios 转载 + 耶邮转引）。
    ('2026-12-21', '众议院表决五项芯片出口管制法案'): [
        ('S. 6088 立法进程（参院 12-20 一致同意通过、众院 12-21 以 331—0 通过，congress.gov）', 'https://www.congress.gov/bill/119th-congress/senate-bill/6088'),
        ('美国众议院书记官办公室 Roll 382（2026-12-21，331—0）', 'https://clerk.house.gov/evs/2026/roll382.xml'),
        ('国会山报 2026-12-21（众院通过芯片出口管制法案送总统）', 'https://thehill.com/homenews/house/6295726-house-passes-chip-bills-export-controls-china'),
    ],
    ('2026-12-22', '特朗普在海湖庄园会见以色列总理艾森科特'): [
        ('Axios 2026-12-19（特朗普首次会晤艾森科特议程，雅虎新闻转载）', 'https://www.yahoo.com/news/politics/articles/axios-trump-gauge-eisenkot-iran-154133806.html'),
        ('《耶路撒冷邮报》2026-12-19（转引 Axios：会晤定于 12-22）', 'http://app.jpost.com/israel-news/politics-and-diplomacy/article-918690'),
        ('央视新闻 2026-12-22（特朗普称以色列今后不再需要美国资金援助）', 'https://ysxw.cctv.cn/article.html?toc_style_id=feeds_default&item_id=1425359703398681711&channelId=1119'),
    ],
    # 2026-12-21 批次：NDAA 未成法致军人奖金与特殊津贴授权届满（参院书记官表决页 + 星条旗报）；
    # 待定面板新增 FISA 702 六个月延期签署、改名后的 NDAA 立法进程（均钉死一手链接）。
    ('2026-12-31', '逾 30 项军人奖金与特殊津贴授权届满'): [
        ('参议院书记官 Roll Call 340（2026-12-20，S. 4784 推进动议 56—42 未过）', 'https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00340.htm'),
        ('S. 4784 立法进程（congress.gov）', 'https://www.congress.gov/bill/119th-congress/senate-bill/4784'),
        ('《星条旗报》2026-12-18（逾 30 项军人奖金与特殊津贴 12-31 届满）', 'https://www.stripes.com/theaters/us/2026-12-18/ndaa-military-bonus-pay-23795530.html'),
    ],
    ('2026-12-20', 'FISA 第 702 条六个月延期法案（S. 1353）签署'): [
        ('美国参议院书记官 Record Vote 339（2026-12-20，73—25）', 'https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00339.htm'),
        ('S. 1353 立法进程（congress.gov）', 'https://www.congress.gov/bill/119th-congress/senate-bill/1353'),
        ('Politico 2026-12-20（参院通过六个月延期送总统）', 'https://www.politico.com/news/2026/12/20/senate-approves-6-month-spy-power-renewal-01222167'),
    ],
    ('2026-11-09', '2027 财年国防授权法（NDAA）立法进程'): [
        ('H.R. 8800 立法进程（FY27 国防授权法，众院 07-22 通过）', 'https://www.congress.gov/bill/119th-congress/house-bill/8800'),
        ('S. 4784 立法进程（参院 12-20 推进动议 56—42 未过）', 'https://www.congress.gov/bill/119th-congress/senate-bill/4784'),
        ('参议院书记官 Roll Call 340（2026-12-20）', 'https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00340.htm'),
    ],
    # 2026-12-22 批次：白宫无烟煤 232 公告（生效日）；待定面板新增 S. 6088 签署。
    ('2027-01-11', '232 条款无烟煤 100% 关税生效'): [
        ('白宫 2026-12-21 公告《Adjusting Imports of Anthracite Coal into the United States》', 'https://www.whitehouse.gov/presidential-actions/2026/12/adjusting-imports-of-anthracite-coal-into-the-united-states/'),
    ],
    ('2026-12-21', '《出口管制现代化法案》（S. 6088）签署'): [
        ('S. 6088 立法进程（参院 12-20 一致同意通过、众院 12-21 通过，congress.gov）', 'https://www.congress.gov/bill/119th-congress/senate-bill/6088'),
        ('美国众议院书记官办公室 Roll 382（2026-12-21，331—0）', 'https://clerk.house.gov/evs/2026/roll382.xml'),
        ('国会山报 2026-12-21（众院通过芯片出口管制法案送总统）', 'https://thehill.com/homenews/house/6295726-house-passes-chip-bills-export-controls-china'),
    ],
    # 2026-12-23 批次：12-22 联邦公报新刊规则三条（BIS 关键矿产黑粉更正、国务院 ITAR 再出口豁免、DOE 反歧视规定延期），
    # 均钉死联邦公报原文，不走机构首页兜底。
    ('2027-01-05', 'BIS 黑粉定义扩大与许可申请要求生效'): [
        ('联邦公报 2026-26073（91 FR 84479）', 'https://www.federalregister.gov/d/2026-26073'),
    ],
    ('2027-02-22', '国务院 ITAR 再出口与再转让豁免规则生效'): [
        ('联邦公报 2026-26072（91 FR 84504）', 'https://www.federalregister.gov/d/2026-26072'),
    ],
    ('2027-06-21', 'DOE 联邦资助项目反歧视规定废止生效（延期后）'): [
        ('联邦公报 2026-26015（91 FR 84471）', 'https://www.federalregister.gov/d/2026-26015'),
        ('联邦公报 2026-26016（91 FR 84472）', 'https://www.federalregister.gov/d/2026-26016'),
        ('联邦公报 2026-26018（91 FR 84471）', 'https://www.federalregister.gov/d/2026-26018'),
    ],
    # 2026-12-24 批次：农业法案签署、12-23 联邦公报规则（财政部稳定币、FinCEN 吹哨人、IRS 退税抵免、
    # BOEM 财务保证、SEC Reg NMS、EPA TCE）、SNAP 行政令期限、中美关税休战延期。
    ('2026-12-23', '《2026 年农业、食品与国家安全法》签署成法'): [
        ('白宫 2026-12-23 签署声明（H.R. 11270）', 'https://www.whitehouse.gov/briefings-statements/2026/12/congressional-bill-h-r-11270-signed-into-law/'),
        ('白宫 2026-12-23 事实清单（农业法案）', 'https://www.whitehouse.gov/fact-sheets/2026/12/fact-sheet-president-donald-j-trump-signs-the-farm-bill-into-law/'),
    ],
    ('2027-01-18', '财政部 GENIUS 法州监管实质相似规则过渡安全港生效'): [
        ('联邦公报 2026-26548（2026-12-30 刊发）', 'https://www.federalregister.gov/d/2026-26548'),
        ('财政部 2026-12-23 新闻稿（sb0721）', 'https://home.treasury.gov/news/press-releases/sb0721/'),
        ('规则文本（TREAS-DO-2026-0232）', 'https://home.treasury.gov/system/files/136/TreasuryStateSimilarityFinalRule.pdf'),
    ],
    ('2027-01-22', 'FinCEN 吹哨人激励与保护规则生效'): [
        ('联邦公报 2026-26205（91 FR 85902）', 'https://www.federalregister.gov/d/2026-26205'),
        ('财政部 2026-12-21 新闻稿（sb0719）', 'https://home.treasury.gov/news/press-releases/sb0719/'),
    ],
    ('2027-02-22', 'IRS 限制非合格外国人申领退税型税收抵免规则生效'): [
        ('联邦公报 2026-26208（91 FR 85190）', 'https://www.federalregister.gov/d/2026-26208'),
        ('财政部 2026-12-21 新闻稿（sb0720）', 'https://home.treasury.gov/news/press-releases/sb0720/'),
    ],
    ('2027-02-22', 'BOEM 海上油气租赁财务保证规则生效'): [
        ('联邦公报 2026-26136（91 FR 85552）', 'https://www.federalregister.gov/d/2026-26136'),
    ],
    ('2027-03-23', 'SNAP 诚信行政令首轮拟议规则期限'): [
        ('白宫 2026-12-23 行政令《Protecting the Integrity of the Supplemental Nutrition Assistance Program》', 'https://www.whitehouse.gov/presidential-actions/2026/12/protecting-the-integrity-of-the-supplemental-nutrition-assistance-program/'),
        ('白宫 2026-12-23 事实清单', 'https://www.whitehouse.gov/fact-sheets/2026/12/fact-sheet-president-donald-j-trump-protects-the-integrity-of-the-supplemental-nutrition-assistance-program/'),
    ],
    ('2027-06-21', 'SEC 废止 Reg NMS 交易通盘规则生效'): [
        ('联邦公报 2026-26206（91 FR 85630）', 'https://www.federalregister.gov/d/2026-26206'),
    ],
    ('2027-07-10', '中美关税休战延期期满（延期后）'): [
        ('中国商务部 2026-12-24 新闻发言人谈话',
         'https://www.mofcom.gov.cn/xwfb/xwfyrth/art/2026/art_ea05399281f4491ca83e45098ee11663.html'),
        ('美联社 2026-12-23（美中同意将休战延至 2027-07-10）', 'https://apnews.com/article/china-us-trade-truce-trump-35c0c1d24eaae230333cc930de3d7061'),
        ('南华早报 2026-12-23（贝森特与格里尔联合声明）', 'https://www.scmp.com/news/china/diplomacy/article/3379178/us-china-extend-busan-trade-truce-6-months-days-after-trump-xi-meeting'),
    ],
    ('2027-12-31', 'EPA TCE 部分合规期限延至'): [
        ('联邦公报 2026-26112（91 FR 85221）', 'https://www.federalregister.gov/d/2026-26112'),
    ],
}


# 来源等级：p = 一手（政府/国际组织/主办方），w = 通讯社与公共广播，m = 媒体/聚合。
# 排序时 p > w > m，最多取前 3 条——「能点到原文时不要给转述」。
WIRE_HOSTS = ('xinhuanet.com', 'news.cn', 'cnr.cn', 'cctv.cn', 'cctv.com', 'news.cctv.com',
              'people.com.cn', 'apnews.com', 'reuters.com', 'chinanews.com.cn', 'ce.cn',
              'aa.com.tr')
OFFICIAL_TLDS = ('.gov', '.gov.', '.mil', '.int', '.europa.eu', 'un.org', 'imf.org',
                 'worldbank.org', 'oecd.org', 'wto.org', 'g20.org', 'apec.org', 'asean.org',
                 'unfccc.int', 'wam.ae', 'gov.uk', 'gov.cn', 'boe.es',
                 'nyse.com', 'uscode.house.gov',
                 # 会议主办方官网：与政府/国际组织同属一手，不能按媒体计
                 'weforum.org', 'securityconference.org')


def link_tier(url):
    host = url.split('/')[2].lower() if '://' in url else ''
    if host in WIRE_HOSTS or any(host.endswith('.' + h) or host == h for h in WIRE_HOSTS):
        return 'w'
    # 域名边界匹配：'.int' 这类后缀须落在「主域标签结束」处，
    # 否则 internazionale.it 之类主机名会被误判为国际组织（一手）。
    if any(host.endswith(t) or re.search(re.escape(t) + r'(?=[./]|$)', host)
           for t in OFFICIAL_TLDS):
        return 'p'
    return 'm'


def sort_by_tier(links):
    order = {'p': 0, 'w': 1, 'm': 2}
    return sorted(links, key=lambda x: order.get(x[2], 3))


def classify_links(ev):
    """返回 [(label, url, tier)]，按来源等级排序后取前 3 条。"""
    ov = OVERRIDES.get((ev.get('d') or '', ev.get('title') or ''))
    if ov:
        cand = [(t, u) for t, u in ov]
        return sort_by_tier([(t, u, link_tier(u)) for t, u in cand])[:MAX_LINKS]

    text = note_source(ev)
    year = year_of(ev)
    cand, seen = [], set()

    def add(label, url):
        url = url.replace('{year}', year)
        if url in seen:
            return
        seen.add(url)
        cand.append((label, url, link_tier(url)))

    # 先收集全部候选，再按 p > w > m 排序取前三条——
    # 若边收边截，排在后面的机构官网会被前面的媒体挤掉。
    for label, url in fr_links(text):
        add(label, url)
    for label, url in explicit_domain(text):
        add(label, url)
    for pat, label, url in PUBLISHERS:
        if re.search(pat, text):
            add(label, url)
    if not cand:
        for pat, label, url in FALLBACK_BY_TITLE:
            if re.search(pat, ev.get('title') or ''):
                add(label, url)
                break
    return sort_by_tier(cand)[:MAX_LINKS]


# ---------------------------------------------------------------- 读写

def load(path):
    with open(path, encoding='utf-8') as f:
        html = f.read()
    m = BLOCK_RE.search(html)
    if not m:
        sys.exit('错误：%s 中没有 id="us-cal-data" 数据块' % path)
    return html, m, json.loads(m.group(2), object_pairs_hook=collections.OrderedDict)


def cmd_stats(args):
    _h, _m, data = load(args.portal)
    evs = data['events']
    urls = collections.Counter()
    none, total = [], 0
    for e in evs:
        links = classify_links(e)
        if not links:
            none.append((e.get('d'), e.get('title')))
        for _l, u, _k in links:
            urls[u] += 1
        total += len(links)
    print('事件 %d 条，链接 %d 条，唯一 URL %d 个' % (len(evs), total, len(urls)))
    print('无链接条目 %d 条' % len(none))
    for d, t in none[:10]:
        print('  -', d, t)
    if args.urls:
        print('\n=== 唯一 URL（按使用次数）===')
        for u, c in urls.most_common():
            print('%4d  %s' % (c, u))
    return 0


def cmd_apply(args):
    html, m, data = load(args.portal)
    n = 0
    for e in data['events']:
        links = classify_links(e)
        arr = [collections.OrderedDict([('t', t), ('u', u), ('k', k)]) for t, u, k in links]
        if e.get('links') != arr:
            e['links'] = arr
            n += 1
    # 待定事项同样补链接
    np = 0
    for p in data.get('pending', []):
        links = classify_links({'d': p.get('from', ''), 'title': p.get('title', ''),
                                'note': '来源：' + (p.get('src') or '')})
        arr = [collections.OrderedDict([('t', t), ('u', u), ('k', k)]) for t, u, k in links]
        if p.get('links') != arr:
            p['links'] = arr
            np += 1
    print('事件补链接 %d 条，待定 %d 条' % (n, np))
    if args.dry_run:
        print('--dry-run：未写入')
        return 0
    block = '\n' + json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    with open(args.portal, 'w', encoding='utf-8') as f:
        f.write(html[:m.start(2)] + block + html[m.end(2):])
    print('已写入 %s' % args.portal)
    return 0


def cmd_check(args):
    _h, _m, data = load(args.portal)
    bad = []
    for e in data['events'] + data.get('pending', []):
        links = e.get('links') or []
        k = '%s %s' % (e.get('d') or e.get('from'), e.get('title'))
        if not links:
            bad.append((k, '没有来源链接'))
        if len(links) > MAX_LINKS:
            bad.append((k, '链接超过 %d 条' % MAX_LINKS))
        for l in links:
            u = l.get('u') or ''
            if not u.startswith('https://') and not u.startswith('http://'):
                bad.append((k, '链接协议不合法：%s' % u))
            if not l.get('t'):
                bad.append((k, '链接缺少标签：%s' % u))
    print('条目 %d 条' % (len(data['events']) + len(data.get('pending', []))))
    if bad:
        print('[未通过] %d 项：' % len(bad))
        for k, msg in bad[:20]:
            print('  %s  ← %s' % (k, msg))
        return 1
    print('[通过] 每条均有 1—%d 个来源链接，协议合法。' % MAX_LINKS)
    return 0


def main():
    ap = argparse.ArgumentParser(description='大事日历来源链接')
    ap.add_argument('--portal', default=DEFAULT_PORTAL)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('stats', help='覆盖情况，--urls 列出唯一 URL')
    s.add_argument('--urls', action='store_true')
    s.set_defaults(func=cmd_stats)
    a = sub.add_parser('apply', help='写入 links（幂等）')
    a.add_argument('--dry-run', action='store_true')
    a.set_defaults(func=cmd_apply)
    c = sub.add_parser('check', help='校验链接数量与协议')
    c.set_defaults(func=cmd_check)
    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == '__main__':
    main()
