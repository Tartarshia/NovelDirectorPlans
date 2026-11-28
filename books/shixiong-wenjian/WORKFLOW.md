
# 《我师兄实在太稳健了》维护说明

## 本地底本与章节定位

脚本位于本仓库 `scripts/`。在 PowerShell 中，从 NovelVoice 运行下列命令。`$edition` 指向经核对的本地 EPUB。Python 3.11 或更新版本可使用底本索引脚本。

```powershell
$work = 'output/director/shixiong-wenjian'
python -X utf8 ../NovelDirectorPlans/scripts/index_wenjian.py $edition $work
```

正文为 `c0001` 至 `c0761`，番外为 `x001` 至 `x003`。段号以 XHTML `p` 为单位，从 1 开始；同段 `br` 保留为换行。折叠行内空白并去掉首尾空白，剔除空段，保留有效分隔段、段内附文和完结标记。章标题由 NCX 单独保存。章节散列取编号顺序的段落字符串数组，使用 UTF-8 紧凑 JSON。证据散列取指定段的 UTF-8 文本。将 `章 ID:p段号` 和 `source-chapters/<章 ID>.json` 对照即可回查。

## 逐章推进与恢复

打开全文时在本地 `read-timing/<章 ID>.start` 写实际 UTC ISO 8601 开始时点，精读完写 `<章 ID>.end`。记录这次全文阅读的时段。将分场、人物变化和证据并列写入本书 `chapter_direction/<章 ID>.json`。未决处写 `pending`，后章证据附回原来的判断并标明揭示章段。作者附文以 `author_note` 登记；角色接续中记录章末已完成与尚待执行的行动。

```powershell
python ../NovelDirectorPlans/scripts/wenjian_package.py settle $work --chapter c0001
python ../NovelDirectorPlans/scripts/check_usage.py --record "$work/quota/c0001.json"
python ../NovelDirectorPlans/scripts/wenjian_package.py recover $work
```

`settle` 落盘回执和段落指纹，再用本地原文重检分场覆盖、回执散列和证据定位，通过后推进本地 `progress.json`。该文件区分连续已落盘、Git HEAD 已提交和下一未读章。`recover` 可从已有文件重建；批次提交后执行一次，同步已提交进度。公开目录中的进度快照记录本批已校验范围。本地材料、完整原文和额度日志保存在 NovelVoice 被忽略的工作区。

每章结尾按纽约时间判定额度。周一至周五 09:00–17:00，五小时剩余低于 15% 时落盘停手，待明确恢复。其他时段记录并继续，遇服务实际限流或查询失败如实报告。停下时不启动等待或轮询。

## 批次核对与打包

按自然段落写批次说明和受影响引用，核对重要身份、知情及时间切换。阶段收束时检查覆盖以及下一阶段开场的连续性。导演阶段按叙事划分，属于编辑说明。阶段完成后可打本地标签。提交写章节范围和主要变化。

```powershell
python ../NovelDirectorPlans/scripts/package.py export --book shixiong-wenjian --source $work
python ../NovelDirectorPlans/scripts/validate_attribution.py --book shixiong-wenjian --source $work
python ../NovelDirectorPlans/scripts/package.py archive --book shixiong-wenjian
```

阶段收束时在导出后运行 `python ../NovelDirectorPlans/scripts/wenjian_package.py audit $work --epub $edition`。此检查重新解析整个 EPUB，逐一比对正文、番外的本地原文副本、目录及当前已读记录。

散列、段号、场景覆盖、回执和清单由程序检查，意图、演绎与知情边界由导演稿做语义复核。导出清单、压缩包与本书书籍目录隔离。公开推送或创建 Release 需另行取得用户授权。
