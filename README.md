# MyBooks WordWise

MyBooks 工具箱外部工具。为书库里的英文 EPUB 或 AZW3 生成生词注释：

- AZW3 → Kindle：生成 Word Wise 注释位置文件和释义词典。
- EPUB → 其它阅读器：生成带注音和脚注的注解版 EPUB。

释义通过 mydict 词典服务获取，查过的词保存在服务端的词典库里，后续的书不再重复查询。

## 目录

```
manifest.json          工具元数据与路由
backend/               后端实现
frontend/              iframe 页面
scripts/build.py       打包与包结构校验
scripts/build_lemma_index.py  生成词形索引
tests/                 单元测试
docs/                  产品设计与技术方案
```

## 构建词形索引

`backend/data/lemma_index.db` 已随仓库提供。需要重建时，从 Proficiency v1.2.1 准备两份数据：

- 发布包 `en_en.tar.bz2` 里的 `kindle_en_en_v1.db`
- 仓库里的 `kindle_enabled_lemmas.json`

```bash
python3 scripts/build_lemma_index.py \
  --json /path/kindle_enabled_lemmas.json \
  --db /path/kindle_en_en_v1.db \
  --out backend/data/lemma_index.db
```

## 测试与打包

```bash
python3 -m unittest discover -s tests -v
python3 scripts/build.py
```

产物在 `dist/wordwise-0.1.0.zip`，归档根目录直接包含 `manifest.json`、`backend/`、`frontend/` 和 `icon.png`。

## 配置

默认词典服务地址是 `https://mybooks.top/dict`。页面上的设置会保存到服务端的工具配置里。

默认 Token 以 Base64 形式内置在后端，用于开箱即用；Token 轮换后可在工具设置里覆盖。

## 文档

- 产品设计：`docs/产品设计.md`
- 技术方案：`docs/技术方案.md`
- 实现说明：`artifacts/20261210-wordwise/04-impl.md`
