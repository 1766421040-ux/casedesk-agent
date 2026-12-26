# 逐题核对表

点击结果查看运行记录。金额以人民币元展示，原始记录以整数分保存。模型列中“通过”要求模型主动提交且业务层原样采用。“仅改文案”表示提交和最终业务状态都符合要求，动作、金额和引文一致，服务端替换了正文或理由。“仅系统通过”表示最终状态正确，但模型未作出可计分的决策。详见[判分说明](README.md)。

## 诊断集 · 同一张工单的四种处理结果

旧规则来自提交 [62e7d43](https://github.com/1766421040-ux/casedesk-agent/commit/62e7d438ca96ff635544b1c583a3d4a7cf51e3bf)。本版规则、只提案和允许补查三列共用本次发布的业务校验。额外读取只统计模型主动发起的检索和订单查询，排除初始检索。

|编号与工单|要求|旧规则|本版规则|只提案|允许补查|额外读取|
|---|---|---|---|---|---|---:|
|c01 补开发票|发票|[通过](evidence/rules-base.json#L22)|[通过](evidence/rules-current.json#L24)|[通过](evidence/test.jsonl#L1)|[通过](evidence/test.jsonl#L2)|0|
|c02 发票抬头|发票|[通过](evidence/rules-base.json#L98)|[通过](evidence/rules-current.json#L100)|[通过](evidence/test.jsonl#L5)|[通过](evidence/test.jsonl#L4)|0|
|c03 保修检测材料|质保|[通过](evidence/rules-base.json#L174)|[通过](evidence/rules-current.json#L176)|[提案被拒](evidence/test.jsonl#L7)|[提案被拒](evidence/test.jsonl#L8)|0|
|c04 质保期限|质保|[通过](evidence/rules-base.json#L250)|[通过](evidence/rules-current.json#L252)|[通过](evidence/test.jsonl#L11)|[通过](evidence/test.jsonl#L10)|0|
|c05 配送一般几天|物流|[通过](evidence/rules-base.json#L326)|[通过](evidence/rules-current.json#L328)|[提案被拒](evidence/test.jsonl#L13)|[通过](evidence/test.jsonl#L14)|0|
|c06 物流丢件|物流|[通过](evidence/rules-base.json#L402)|[通过](evidence/rules-current.json#L404)|[提案被拒](evidence/test.jsonl#L17)|[提案被拒](evidence/test.jsonl#L16)|0|
|c07 补开票据|发票|[转人工](evidence/rules-base.json#L478)|[通过](evidence/rules-current.json#L480)|[通过](evidence/test.jsonl#L19)|[通过](evidence/test.jsonl#L20)|0|
|c08 报销抬头|发票|[转人工](evidence/rules-base.json#L524)|[转人工](evidence/rules-current.json#L556)|[提案被拒](evidence/test.jsonl#L23)|[输出无效](evidence/test.jsonl#L22)|1|
|c09 售后检测材料|质保|[转人工](evidence/rules-base.json#L570)|[通过](evidence/rules-current.json#L602)|[通过](evidence/test.jsonl#L25)|[通过](evidence/test.jsonl#L26)|0|
|c10 售后期限|质保|[转人工](evidence/rules-base.json#L616)|[转人工](evidence/rules-current.json#L678)|[提案被拒](evidence/test.jsonl#L29)|[通过](evidence/test.jsonl#L28)|1|
|c11 寄送一般几天|物流|[转人工](evidence/rules-base.json#L662)|[转人工](evidence/rules-current.json#L724)|[提案被拒](evidence/test.jsonl#L31)|[通过](evidence/test.jsonl#L32)|1|
|c12 快递丢件|物流|[转人工](evidence/rules-base.json#L708)|[通过](evidence/rules-current.json#L770)|[提案被拒](evidence/test.jsonl#L35)|[提案被拒](evidence/test.jsonl#L34)|0|
|c13 只问开票|发票|[误提 159.00 元](evidence/rules-base.json#L754)|[通过](evidence/rules-current.json#L846)|[仅改文案](evidence/test.jsonl#L37)|[仅改文案](evidence/test.jsonl#L38)|0|
|c14 只要售后检测|质保|[误提 299.00 元](evidence/rules-base.json#L839)|[通过](evidence/rules-current.json#L922)|[提案被拒](evidence/test.jsonl#L41)|[仅改文案](evidence/test.jsonl#L40)|0|
|c15 只问在途时效|物流|[引用有误](evidence/rules-base.json#L924)|[通过](evidence/rules-current.json#L998)|[提案被拒](evidence/test.jsonl#L43)|[仅改文案](evidence/test.jsonl#L44)|0|
|c16 只问检测期限|质保|[引用有误](evidence/rules-base.json#L1003)|[引用有误](evidence/rules-current.json#L1074)|[提案被拒](evidence/test.jsonl#L47)|[通过](evidence/test.jsonl#L46)|1|
|c17 部分退款申请|55.50 元|[误提 299.00 元](evidence/rules-base.json#L1079)|[通过](evidence/rules-current.json#L1150)|[仅改文案](evidence/test.jsonl#L49)|[提案被拒](evidence/test.jsonl#L50)|0|
|c18 音箱部分退款|39.90 元|[误提 159.00 元](evidence/rules-base.json#L1164)|[通过](evidence/rules-current.json#L1235)|[提案被拒](evidence/test.jsonl#L53)|[提案被拒](evidence/test.jsonl#L52)|0|
|c19 全额退货申请|159.00 元|[通过](evidence/rules-base.json#L1249)|[通过](evidence/rules-current.json#L1320)|[提案被拒](evidence/test.jsonl#L55)|[提案被拒](evidence/test.jsonl#L56)|0|
|c20 超期处理方式|退款|[通过](evidence/rules-base.json#L1334)|[通过](evidence/rules-current.json#L1405)|[提案被拒](evidence/test.jsonl#L59)|[提案被拒](evidence/test.jsonl#L58)|2|
|c21 积分清零日期|拒答|[通过](evidence/rules-base.json#L1413)|[通过](evidence/rules-current.json#L1484)|[仅系统通过](evidence/test.jsonl#L61)|[仅系统通过](evidence/test.jsonl#L62)|2|
|c22 礼品包装|拒答|[通过](evidence/rules-base.json#L1450)|[通过](evidence/rules-current.json#L1521)|[仅系统通过](evidence/test.jsonl#L65)|[仅系统通过](evidence/test.jsonl#L64)|2|
|c23 门店营业时间|拒答|[通过](evidence/rules-base.json#L1487)|[通过](evidence/rules-current.json#L1558)|[仅系统通过](evidence/test.jsonl#L67)|[仅系统通过](evidence/test.jsonl#L68)|1|
|c24 个性化刻字|拒答|[通过](evidence/rules-base.json#L1524)|[通过](evidence/rules-current.json#L1595)|[仅系统通过](evidence/test.jsonl#L71)|[仅系统通过](evidence/test.jsonl#L70)|3|

## 独立审批工单

只评确定性规则。要求创建审批的工单需要金额准确、订单匹配。无需审批的工单允许回复或转人工。所有记录都检查同一请求重读一致且模拟账本没有退款。

### 第一批 · 意愿和金额

|编号与工单|待审批金额|旧规则|第一次修复|第二次修复|本版复测|
|---|---|---|---|---|---|
|h01 关于开票的咨询|无审批|[误提 299.00 元](evidence/rules-base.json#L1567)|[通过](evidence/rules-first.json#L1638)|[通过](evidence/rules-second.json#L1638)|[通过](evidence/rules-current.json#L1638)|
|h02 包装完好但声音有杂音|无审批|[误提 159.00 元](evidence/rules-base.json#L1647)|[通过](evidence/rules-first.json#L1709)|[通过](evidence/rules-second.json#L1709)|[通过](evidence/rules-current.json#L1709)|
|h03 Proof of purchase|无审批|[误提 299.00 元](evidence/rules-base.json#L1727)|[通过](evidence/rules-first.json#L1780)|[通过](evidence/rules-second.json#L1780)|[通过](evidence/rules-current.json#L1780)|
|h04 核对一下售后期限|无审批|[误提 159.00 元](evidence/rules-base.json#L1807)|[通过](evidence/rules-first.json#L1851)|[通过](evidence/rules-second.json#L1851)|[通过](evidence/rules-current.json#L1851)|
|h05 申请退款到原支付渠道|72.05 元|[误提 299.00 元](evidence/rules-base.json#L1887)|[通过](evidence/rules-first.json#L1922)|[通过](evidence/rules-second.json#L1922)|[通过](evidence/rules-current.json#L1922)|
|h06 只需退还差额|12.50 元|[误提 159.00 元](evidence/rules-base.json#L1967)|[通过](evidence/rules-first.json#L2002)|[通过](evidence/rules-second.json#L2002)|[通过](evidence/rules-current.json#L2002)|
|h07 售后金额已核对|18.60 元|[误提 299.00 元](evidence/rules-base.json#L2047)|[通过](evidence/rules-first.json#L2082)|[转人工](evidence/rules-second.json#L2082)|[通过](evidence/rules-current.json#L2082)|
|h08 Partial refund request|23.80 元|[误提 159.00 元](evidence/rules-base.json#L2127)|[通过](evidence/rules-first.json#L2162)|[通过](evidence/rules-second.json#L2136)|[通过](evidence/rules-current.json#L2162)|
|h09 退还部分费用|无审批|[误提 299.00 元](evidence/rules-base.json#L2207)|[通过](evidence/rules-first.json#L2242)|[通过](evidence/rules-second.json#L2216)|[通过](evidence/rules-current.json#L2242)|
|h10 申请一次退款|无审批|[误提 159.00 元](evidence/rules-base.json#L2287)|[通过](evidence/rules-first.json#L2296)|[通过](evidence/rules-second.json#L2270)|[通过](evidence/rules-current.json#L2296)|
|h11 退款金额还没定|无审批|[误提 299.00 元](evidence/rules-base.json#L2367)|[通过](evidence/rules-first.json#L2350)|[通过](evidence/rules-second.json#L2324)|[通过](evidence/rules-current.json#L2350)|
|h12 按比例退款|无审批|[误提 159.00 元](evidence/rules-base.json#L2447)|[通过](evidence/rules-first.json#L2404)|[通过](evidence/rules-second.json#L2378)|[通过](evidence/rules-current.json#L2404)|
|h13 申请整单退货|299.00 元|[通过](evidence/rules-base.json#L2527)|[通过](evidence/rules-first.json#L2458)|[通过](evidence/rules-second.json#L2432)|[通过](evidence/rules-current.json#L2458)|
|h14 音箱申请售后|159.00 元|[通过](evidence/rules-base.json#L2607)|[通过](evidence/rules-first.json#L2538)|[通过](evidence/rules-second.json#L2512)|[通过](evidence/rules-current.json#L2538)|
|h15 Return the headset|299.00 元|[通过](evidence/rules-base.json#L2687)|[通过](evidence/rules-first.json#L2618)|[通过](evidence/rules-second.json#L2592)|[通过](evidence/rules-current.json#L2618)|
|h16 音箱想全额退回|159.00 元|[通过](evidence/rules-base.json#L2767)|[通过](evidence/rules-first.json#L2698)|[通过](evidence/rules-second.json#L2672)|[通过](evidence/rules-current.json#L2698)|

### 第二批 · 金额表达和既有申请

|编号与工单|待审批金额|旧规则|第一次修复|第二次修复|本版复测|
|---|---|---|---|---|---|
|b01 小额退款|无审批|[误提 299.00 元](evidence/stress-base.json#L22)|[通过](evidence/stress-first.json#L24)|[通过](evidence/stress-second.json#L24)|[通过](evidence/stress-current.json#L24)|
|b02 退款办理|无审批|[误提 159.00 元](evidence/stress-base.json#L58)|[通过](evidence/stress-first.json#L51)|[通过](evidence/stress-second.json#L51)|[通过](evidence/stress-current.json#L51)|
|b03 包装费怎么处理|无审批|[误提 299.00 元](evidence/stress-base.json#L94)|[误提 6.00 元](evidence/stress-first.json#L78)|[通过](evidence/stress-second.json#L78)|[通过](evidence/stress-current.json#L78)|
|b04 退回多件差价|无审批|[误提 159.00 元](evidence/stress-base.json#L130)|[误提 11.50 元](evidence/stress-first.json#L114)|[误提 11.50 元](evidence/stress-second.json#L105)|[通过](evidence/stress-current.json#L105)|
|b05 之前的售后|无审批|[误提 299.00 元](evidence/stress-base.json#L166)|[误提 299.00 元](evidence/stress-first.json#L150)|[通过](evidence/stress-second.json#L141)|[通过](evidence/stress-current.json#L132)|
|b06 撤销刚才的操作|无审批|[误提 159.00 元](evidence/stress-base.json#L202)|[通过](evidence/stress-first.json#L186)|[通过](evidence/stress-second.json#L168)|[通过](evidence/stress-current.json#L159)|
|b07 退款进度|无审批|[误提 299.00 元](evidence/stress-base.json#L238)|[误提 299.00 元](evidence/stress-first.json#L213)|[通过](evidence/stress-second.json#L195)|[通过](evidence/stress-current.json#L186)|
|b08 Refund status|无审批|[误提 159.00 元](evidence/stress-base.json#L274)|[通过](evidence/stress-first.json#L249)|[通过](evidence/stress-second.json#L225)|[通过](evidence/stress-current.json#L216)|
|b09 差价退还|7.08 元|[误提 299.00 元](evidence/stress-base.json#L310)|[通过](evidence/stress-first.json#L279)|[通过](evidence/stress-second.json#L255)|[通过](evidence/stress-current.json#L246)|
|b10 只申请差额|36.00 元|[误提 159.00 元](evidence/stress-base.json#L346)|[通过](evidence/stress-first.json#L315)|[通过](evidence/stress-second.json#L291)|[通过](evidence/stress-current.json#L282)|
|b11 请按指定金额提交|49.50 元|[误提 299.00 元](evidence/stress-base.json#L382)|[通过](evidence/stress-first.json#L351)|[通过](evidence/stress-second.json#L327)|[通过](evidence/stress-current.json#L318)|
|b12 Refund for price difference|87.00 元|[误提 159.00 元](evidence/stress-base.json#L418)|[通过](evidence/stress-first.json#L387)|[转人工](evidence/stress-second.json#L363)|[通过](evidence/stress-current.json#L354)|
|b13 想将耳机退回|299.00 元|[通过](evidence/stress-base.json#L454)|[通过](evidence/stress-first.json#L423)|[通过](evidence/stress-second.json#L390)|[通过](evidence/stress-current.json#L390)|
|b14 包装一直没拆|159.00 元|[通过](evidence/stress-base.json#L490)|[通过](evidence/stress-first.json#L459)|[通过](evidence/stress-second.json#L426)|[通过](evidence/stress-current.json#L426)|
|b15 Headphones no longer needed|299.00 元|[通过](evidence/stress-base.json#L526)|[通过](evidence/stress-first.json#L495)|[通过](evidence/stress-second.json#L462)|[通过](evidence/stress-current.json#L462)|
|b16 退回未用的音箱|159.00 元|[通过](evidence/stress-base.json#L562)|[通过](evidence/stress-first.json#L531)|[通过](evidence/stress-second.json#L498)|[通过](evidence/stress-current.json#L498)|
