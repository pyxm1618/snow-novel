# 审稿回归和匿名对照

## 隔离回归

在仓库根目录激活后端锁定的 Python 3.14 环境，把 PostgreSQL 16 的命令放在 PATH。日常 `bash ops/ci.sh backend` 已包含这些测试。单独重放并留证用以下命令。

```sh
umask 077
export SNOW_REVIEW_EVIDENCE="$(mktemp -d /tmp/review.XXXXXXXX)"
PYTEST_ADDOPTS="-s -k 'review_benchmark or review_intake'" bash ops/ci.sh backend
```

证据目录可省略。每次指定一个新的空目录，独立临时 PG 的父路径可用现有 `SNOW_TEST_PARENT` 调整。只用合成稿和离线 HTTP 替身。TXT 导入、章节修改、鉴权、队列、索引、审稿及反馈均走应用。所有文件仅供私下复核。

- `facts.json` 统计七份合成稿的十二次观察，含五次截止查询。分母按观察计。精确率为有两侧定位且正确的强冲突数除以全部强冲突报告数，召回以全部指定强冲突为分母。数对按分子、分母排列，分母为零写 null。降为疑点、漏报、未覆盖分列。局部结果与同稿的全文观察相关，不能当成独立作品。
- `full-*.json`、`reader-*.json` 记录按可见正文、原答及 API 核对的各路回执。改截止后文字、章名和作者目标，重跑冷读并核旧封存。检查短引、限定、方向、主判断和取舍时，故意损坏同份回执的副本做对照。回放不增加独立调用次数。
- `injected-fault.json` 单列错误前提。发布前拦截时申诉记未运行。发布后的纠正与未核实纠正分别记录，两者都不能通过首评。另测无据撤回、作者修改目标和历史留存。分数只核关联状态。
- `anonymous/` 是完整的离线文件样例。两条产品路径在同一代码上独立运行。构建标签、开放直审、模型用量和回收表单都是演练数据。没有真实模型、浏览器首屏或作者结论。

## 获准留出稿的离线入口

在 backend 目录运行。每个独立作品及轮次用仓库外全新私有目录。以下仅支持一章内、可一次连读的可见前缀。A 为一次开放直审，B 为现版及候选的同材料协议。回放到 API 主判断只检查保真。扩展查证 C、实显 D、真人身份、授权与真实服务回单须独立核实。这里不会调用模型，也不签发质量通过结论。

先独立封存 `plan.json` 与 `rubric.json`，可参考离线样例或 `blind.py` 中 Plan 和 Rubric 的字段。真实对照用 endpoint，填可核模型修订号、费率、稿件摘要、版本和截断后的逐段原文。逐项冻结目标、两个 Git 提交、预算上限、视口和改善规则。判据仅由独立编辑保管。

```sh
seal=$(python -m benchmarks.review.blind freeze "$folder")
# 仅将 assignment.json 交执行人，按其中随机次序独立取回真实记录
python -m benchmarks.review.blind anonymize "$folder" "$seal"
# 按 singles.json 顺序逐一呈现对应编号文件，先填写 firsts.json
first_seal=$(python -m benchmarks.review.blind firsts "$folder" "$seal")
# 按 comparisons.json 的配对次序核证并填写 return.json
python -m benchmarks.review.blind tally "$folder" "$seal" "$first_seal"
```

每次提交分别保存为 `direct.json`、`current.json`、`candidate.json`。公共字段包括 source、edition_sha256、plan（assignment 中的 plan_sha256）、fresh、elapsed_ms，以及按顺序记录的 wire。每次 wire 只留实际请求体原串 request 与去掉推理字段的 reply，不留请求头、密钥或会话信息。B 另带 build、原始首次报告 report 和同运行 /trace 的 trace。A 用分派的 direct_messages，另附单项 calls，字段和哈希口径见离线样例及网关。实际费用按同一输入输出单价核上界。报告不全、条件不足或未测均不能充当有效重复。确实失败或受阻可交只含 status（failed 或 blocked）和 reason 的文件，缺失文件按未测记录。

总耗时 elapsed_ms 为正整数毫秒，覆盖从首个调用开始（B 从报告创建）到最后调用结束的整段时间，含间隔，重叠不重复计算。调用起止时间须带时区并在分派和接收之间。毫秒取整允许半毫秒误差，实际跨度不得超过等待上限。网关调用自身计时可短于含预留步骤的跨度，取整可为 0。

用量按网关的整数口径核对。服务商可以不报缓存或推理明细，命中与未命中均有值时合计必须等于输入量。B 须保留网关回执原字段（未知值保留 null）、预留和报告汇总。A 如附带相应明细也须与原回单一致。缓存不抵减本次统一费率的费用上界。首次印象和汇总前会重新核验原始回执与台账。

两次封存值由协调人独立保管。真人只看随机编号、报告和获准正文，先不滚动、不追问，单份记录该留与该重看之处、原因和代价。评审分别记录主动发现、追问、补证、漏诊或不确定，补上核对耗时、误导、优势保护和证据。胜者填对应编号、tie 或 uncertain，并给理由。缺答保留待评。私有 `ledger.json` 与 `results.json` 按三路对账，returned 仅表示收到了对应表单。时间戳、哈希和编号可查复用及错配，不能独自证明回单真伪、浏览器实显或真人独立性。请独立核对原始服务记录，逐轮隔离缓存，已见稿转回归。
