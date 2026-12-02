# 乡镇维修补申提醒重排运行手册

## 重放和核对

初次投入时运行 `seed`，随后查看 `status`。运行 `demo` 会自动重复这两个环节并另外处理一次更新。
如果需要按步骤交接，将样本事件文件中 `seed`、`change`、`restore` 分别提取为 JSON，供 `publish` 使用。
依次核对第一次检索、`change.rejected`、第二次检索、回滚版本和复查结果。完整样本位于 `sample_data/budget_repair_amendments.json`。

## 值守动作

联络员回填「已核对材料、尚未送审」的卡时，单独提交一条带 `backfill` 的命令；`status.reviewed` 列出当前仍有效的已核对卡，`context.review_backfill` 标出本次查询计入的卡。原卡改版并重新发布后，旧回填随之失效，需要按新材料再回填一次。

在 `status` 确认待回退版本，再用单独的发布请求写入 `restore` 及当前 `expected`。命令失败时先读回状态，确认原因码，再决定重试原请求或登记一条新的发布。
文件库使用 WAL。拷贝正在运行的数据库时使用 SQLite 的备份接口，备份内带发布记录、撤回状态与曝光回执。
`docker compose down` 会保留数据卷，下次启动可继续查询；临时重放库由 `demo` 管理。
