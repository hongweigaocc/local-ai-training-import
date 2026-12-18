# Local AI Training Record Import

一个可本地部署的培训信息导入工作台：用本地大模型把培训通知、名单表格和课程大纲抽取成结构化草稿，经过规则校验、人工确认和预检后再写入目标信息库。

> 公开版已移除所有内网地址、单位名称、人员姓名、邮箱、Logo 和业务数据。默认地址均为 127.0.0.1，请按自己的环境配置。

## 它能解决什么

- 从自然语言培训通知中抽取：培训主题、日期、业务归口、内/外训、讲师或机构、地点。
- 从 xlsx/csv/txt 名单中确定性读取参训人员，避免模型编造姓名。
- 支持 docx 课程大纲，新科目缺少大纲时阻止导入。
- 生成结构化草稿，逐字段预览和人工修改。
- 严格校验：日期、枚举、重复人员、缺公司/岗位、原文一致性。
- 写入前先 dry_run，用户确认后才正式导入；重复提交返回幂等结果。
- 支持只读预览模式，避免误写生产数据。

## 架构

```text
浏览器登录页 -> FastAPI 服务 -> 目标信息库 API
                         |
                         +-> 本地 OpenAI 兼容模型 /v1/chat/completions
```

模型只负责结构化抽取，不直接访问数据库；最终写入通过目标信息库现有接口完成。

## 快速开始

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python run.py
```

打开 http://127.0.0.1:8100/ 。首次打开只显示登录页，不会自动登录。

## 环境变量

| 变量 | 说明 | 默认 |
|---|---|---|
| INFO_BASE_URL | 目标信息库 API 根地址 | http://127.0.0.1:8848 |
| MODEL_BASE_URLS | OpenAI 兼容模型地址，逗号分隔 | http://127.0.0.1:8080/v1 |
| MODEL_NAMES | 模型名，逗号分隔，与上面一一对应 | qwen2.5-coder-7b |
| IMPORT_PORT | 本服务端口 | 8100 |
| ENABLE_WRITES | false 时只读预览 | true |

## 安全设计

- 仅管理员角色可登录。
- 页面每次打开都要求主动登录，不自动进入。
- 二次确认文案必须为“确认导入”。
- 正式写入前先调用目标信息库预检接口。
- 模型抽取结果与原文做一致性校验，防止编造单位和人员。
- 写入成功后即使后续步骤失败，也返回部分成功结果，避免重复导入。

## 评测

benchmarks/cases.json 是合成测试数据，不含真实业务数据。运行：

```bash
PYTHONPATH=. python benchmarks/run_benchmark.py --base-url http://127.0.0.1:8080/v1 --model qwen2.5-coder-7b
```

## 测试

```bash
PYTHONPATH=. pytest -q
```

## License

MIT

## Author

hongweigaocc - https://github.com/hongweigaocc
