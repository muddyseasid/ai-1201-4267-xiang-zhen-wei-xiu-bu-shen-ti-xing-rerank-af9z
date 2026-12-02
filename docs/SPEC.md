# 乡镇维修补申提醒重排接口与数据契约

补申卡索引 → 资格分档和补申截止 → 重复事项抑制 → 跨辖区首屏待办。同一查询固定读一个 SQLite 版本。配置表不变时，发布复用之前的模块版本；倒排只复制原有效切片并替换受影响的键。

## 业务请求

- `POST /api/arrange-reminders` 接受 `query`、`scope`、`limit`、`facts` 及可选 `thread`。`query` 最长 480 个字符，结果量上限 20。样本业务字段为 `repair_scope`, `budget_class`, `filing_at`, `minimum_pledge`, `minimum_pool`, `available_reviews`。
- `POST /api/releases` 接受 `command`、`expected`、`reason`、按模块传递的 `operations`、`withdrawals` 或独立 `restore`。每项变更全量替换同键记录，`{"ref":"物料标识","delete":true}` 删除原记录。相同命令重试返回原回执；以同一标识提交不同内容返回 409。
- `POST /api/releases` 还接受独立的 `backfill`，登记「已核对材料、尚未送审」的卡：`[{"ref":"卡标识","reviewed_at":秒,"expires_at":可选秒}]`。回填不改变配置版本，也不单独占用发布号；同一 `command` 重试只生效一次。卡片被改版或删除后旧回填永久失效；`reviewed_at` 之后、`expires_at` 之前才计入排序。回填与 `operations`/`withdrawals`/`restore` 混在同一命令会被拒绝。
- `GET /api/status` 返回已提交的版本号、当前模块摘要和最近 15 次发布。每条查询也记录版本、请求者和结果数量。有效期及窗口为 `[starts, ends)`，时间字段按 UTC 秒处理，样本用独立重放时钟。
- 结果信用度与候选筛选属于业务规则。主要文本通道以标题、别名和原文的命中权重结合当前可见集合的逆文档频率打分；另一条按业务字段独立召回。秩融合对每路第 r 位累加 `权重 / (常数 + r)`，同分按记录号。窗口、权限、禁用和版本条件仍能淘汰命中项。已回填的卡仍参与排序；只有首屏剩最后一个名额时，检索相关性与剩余申报时间都相近的未核对卡才优先于已核对卡，已核对卡明显更临期时仍按原先后。

## 发布表字段

| 模块表 | 职责 | 字段 |
|---|---|---|
| `budget_terms` | 组合词条按业务域和有效期解析，再沿别名展开。 | `form`, `expansions`, `scope`, `priority` |
| `amendment_inbox` | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `label`, `group`, `field`, `keywords`, `location_code`, `quality`, `programs`, `filing_from`, `filing_by`, `case_slug`, `topics`, `pledge_total`, `queue_age`, `community_population`, `pool_headroom`, `subsidy_match`, `private_funding`, `annual_reserve`, `remaining_days`, `required_reviews`, `filing_age`, `owner_latency`, `neighbor_score`, `repair_card_length`, `repeat_reports`, `hazard_grade`, `branch_spread`, `hotspot_count`, `reminder_load`, `district_bound` |
| `eligibility_signals` | 按可申报资金科目筛选补申建议 | `offers`, `requires`, `unknown` |
| `filing_calendar` | 临期优先且给出需要的最短审批耗时 | `start_field`, `end_field`, `span`, `cutoff` |
| `case_similarity` | 按工程标签识别跨条目的相邻补申事项 | `tags`, `minimum`, `boost` |
| `township_balance` | 同一辖区配额与重复事项惩罚 | `cap`, `strength`, `near` |
| `reminder_digest` | 按交付门槛生成业务动作，附参考数据和诊断。 | `group_cap`, `min_score` |

## 异常与恢复

单行时间区间倒置、重复业务键、已删除记录重复删或同一作用域内规则重叠时，发布回执登记原因码，保留同批其他有效变更。
通过 `restore` 指向已提交版本，系统提交一个新的发布号。撤回登记及当前的权限或禁用表继续生效，可由发布者单独调整。
查询降级统一由相同业务路径输出。无匹配时 `result` 为空，`context.decision` 返回带 `no_action` 的结论。
