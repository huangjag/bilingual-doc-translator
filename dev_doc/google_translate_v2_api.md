# Google Cloud Translation API v2 (Basic) 开发文档

> 官方参考：https://cloud.google.com/translate/docs/reference/rest/v2/translate
> Python 客户端：https://cloud.google.com/python/docs/reference/translate/latest/google.cloud.translate_v2.client

Cloud Translation - Basic（即 v2 API）提供对标准 NMT 模型与标准 Translation LLM 模型的即时访问，
适合本项目的逐块文本翻译场景。与 v3（Advanced）相比，v2 不支持文档翻译（translateDocument）、
术语表（glossary）与自定义模型。

---

## 1. 端点与认证

**HTTP 端点**

```
POST https://translation.googleapis.com/language/translate/v2
```

**认证方式（二选一）**

1. **API Key**（最简单，v2 推荐）
   将 key 作为 query 参数附加：`?key=YOUR_API_KEY`
2. **OAuth 2.0 / 服务账号**（推荐用于生产）
   通过 `Authorization: Bearer <access_token>` 头，或使用 Google 客户端库自动处理
   `GOOGLE_APPLICATION_CREDENTIALS`。此时**不要**传 `key` 参数。

本项目使用方式：v2 既可用服务账号 JSON 凭证（client library 自动加载），也可改用 API Key。
若走 API Key，无需 gRPC，无需设置 `GRPC_DNS_RESOLVER`（与 v3 不同）。

---

## 2. `translate` 方法

将输入文本翻译为目标语言，返回翻译结果。

### 2.1 请求体字段（JSON）

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `q` | `string` / `string[]` | 是 | 待翻译文本。可传字符串数组以一次翻译多条（最多 **128** 条）。 |
| `target` | `string` | 是 | 目标语言代码（ISO-639，如 `zh`、`en`、`es`）。 |
| `source` | `string` | 否 | 源语言代码。省略时 API 自动检测，并在响应中返回 `detectedSourceLanguage`。 |
| `format` | `string` | 否 | 源文本格式：`"html"`（默认）或 `"text"`。HTML 模式下只翻译标签之间的文本，标签本身保留。 |
| `model` | `string` | 否 | 翻译模型。`nmt`（默认）或标准 Translation LLM 的完整资源名，例如：<br>`projects/PROJECT_ID/locations/REGION/models/general/translation-llm`。Basic 不支持自定义模型。 |
| `cid` | `string[]` | 否 | 自定义 ID（customization id），用于旧版自定义翻译。 |

**关键约束**

- 单次请求最多 128 条 `q`（批处理时注意分片）。
- `format=html` 时，API 不会翻译 HTML 标签，仅翻译标签间文本，并尽量保留标签结构。
  这对本项目"逐块/段落对照"非常有用——可直接把含内联标签的块文本整体翻译。
- 不支持 XML 等其它标记语言，结果未定义。

### 2.2 请求示例

```bash
curl -X POST \
  -H "Content-Type: application/json; charset=utf-8" \
  -d '{
    "q": ["The old lighthouse stood on the edge of the cliff.", "Hello, world!"],
    "source": "en",
    "target": "es",
    "format": "text"
  }' \
  "https://translation.googleapis.com/language/translate/v2?key=YOUR_API_KEY"
```

使用 Translation LLM 模型（Basic）：

```bash
curl -X POST \
  -H "Content-Type: application/json; charset=utf-8" \
  -d '{
    "q": ["The old lighthouse stood on the edge of the cliff."],
    "target": "es",
    "model": "projects/PROJECT_ID/locations/REGION_NAME/models/general/translation-llm"
  }' \
  "https://translation.googleapis.com/language/translate/v2?key=YOUR_API_KEY"
```

### 2.3 响应结构

```json
{
  "data": {
    "translations": [
      {
        "translatedText": "文本翻译结果",
        "detectedSourceLanguage": "en",   // 仅当未显式传 source 时出现
        "model": "nmt"                     // 仅当显式指定 model 时出现
      }
    ]
  }
}
```

| 字段 | 说明 |
|------|------|
| `data.translations[]` | 与请求中 `q` 顺序一一对应的翻译结果数组。 |
| `translations[].translatedText` | 翻译后的文本（目标语言）。 |
| `translations[].detectedSourceLanguage` | 自动检测到的源语言代码（ISO-639-1）。显式指定 `source` 时不返回。 |
| `translations[].model` | 实际使用的模型。仅当请求显式指定 `model` 时返回。 |

> 注意：v2 的响应包裹在 `data` 对象内；v3 则是直接的 `translations` 数组。
> 在解析响应时需区分两者（本项目若从 v3 迁移到 v2，解析层要相应调整）。

---

## 3. Python 客户端库（google-cloud-translate v2）

安装：

```bash
pip install --upgrade google-cloud-translate
```

### 3.1 客户端与 `translate()` 方法

```python
from google.cloud import translate_v2 as translate

client = translate.Client()   # 自动从 GOOGLE_APPLICATION_CREDENTIALS 读取服务账号

result = client.translate(
    "Hello, world!",          # values: str 或 list[str]
    target_language="zh",     # 必填
    format_="text",           # 可选: "text" | "html"
    source_language="en",     # 可选，省略则自动检测
    model="nmt",              # 可选: "base" | "nmt" | 完整 LLM 资源名
)
print(result["translatedText"])
print(result.get("detectedSourceLanguage"))
```

- `values`：`str` 或 `list[str]`。传列表可批量翻译（受 128 条上限约束）。
- `target_language`：目标语言（默认取客户端实例的 `target_language`，但建议显式传）。
- `format_`：`"text"` 或 `"html"`。
- `source_language`：可选，省略自动检测。
- `model`：可选，如 `"base"`、`"nmt"` 或完整资源名。
- 返回单条时为 `dict`；多条时为 `list[dict]`，每项含
  `translatedText` / `detectedSourceLanguage` / `model` / `input`。

### 3.2 自动检测语言

```python
detection = client.detect("This is a test.")
# detection["language"] -> "en"
# detection["confidence"] -> 0.xx
```

### 3.3 列出支持语言

```python
languages = client.get_languages(target_language="zh")  # 返回 [{name, language}, ...]
```

### 3.4 关键常量

| 常量 | 值 | 含义 |
|------|-----|------|
| `translate_client.ENGLISH_ISO_639` | `"en"` | 英语 ISO 代码 |
| `translate_client.NMT` | `"nmt"` | NMT 模型标识 |
| `translate_client.BASE` | `"base"` | 基础（旧）模型标识 |

---

## 4. 本项目集成要点（与方案对应）

1. **逐块翻译**：将 MinerU 解析出的每个可译 Block 文本收集为 `list[str]`，分片（≤128 条/请求）
   批量调用 `client.translate(values=..., target_language=..., format_="html")`，
   再按原顺序回填到对应 Block。
2. **格式保留**：块内若含内联 HTML 标签（如 `<sup>`、`<a>`），使用 `format_="html"` 让 API
   仅翻译文本、保留标签，最大程度保持排版。
3. **源语言**：默认省略 `source_language` 由 API 自动检测；如需固定（如已知英文论文）可配置传入。
4. **模型**：默认 `"nmt"`；如需更高质量可配置 Translation LLM 资源名（Basic 也支持）。
5. **与 v3 的差异提醒**：
   - 端点 `/language/translate/v2` + `q`/`target`/`source` 命名（非 v3 的 `contents`/`target_language_code`）。
   - 响应包裹在 `data.translations` 中。
   - 无需 gRPC、无需 `GRPC_DNS_RESOLVER=native`（Windows 上 v3 需要的 hack 可移除）。
   - 认证可用 API Key 简化，也可继续用服务账号 JSON。

---

## 5. 配额与限制（摘要）

- 单次 `translate` 请求最多 **128** 条 `q`。
- 字符数、请求频率有配额限制，批量翻译时建议控制并发与分片。
- 详见：https://cloud.google.com/translate/quotas

## 6. 官方文档链接

- REST 参考（v2 translate）：https://cloud.google.com/translate/docs/reference/rest/v2/translate
- Basic 文本翻译指南：https://cloud.google.com/translate/docs/basic/translating-text
- Python 客户端参考：https://cloud.google.com/python/docs/reference/translate/latest/google.cloud.translate_v2.client
- 支持语言：https://cloud.google.com/translate/docs/languages
- 支持格式：https://cloud.google.com/translate/docs/supported-formats
