# QuarkPanTool-WB

一个**零第三方依赖**的夸克网盘本地网页管理工具。用浏览器登录态（Cookie）直接调夸克 Web API，提供文件浏览、搜索、下载、删除/重命名/移动、回收站、重复检测，以及阿里云 OSS 分片上传。

> 仅用于管理**你自己的**网盘文件。所有操作在本地完成，文件不经过任何第三方服务器。

## 功能

| 功能 | 说明 |
| --- | --- |
| 全盘浏览 | 树形目录、面包屑导航、搜索、类型筛选、三种排序 |
| 下载 | 单个/批量下载，走本地代理，绕过 CDN 的 Referer 校验 |
| 导出 | 全盘清单导出 CSV（路径、大小、时间、fid） |
| 重复检测 | 按「文件名 + 大小」标记，只提示不删除 |
| 空间分析 | 按扩展名统计占用 |
| 文件管理 | 软删除（进回收站）、重命名、移动到目录、新建文件夹 |
| 回收站 | 查看、彻底删除（不可恢复） |
| 上传 | 阿里云 OSS 五步分片上传，支持秒传检测 |
| 审计日志 | 所有写操作记入 `manage_log.jsonl`，网页可查 |
| 登录管理 | 检查登录态、导入手机号登录后的 Cookie（无需 APP / 扫码 / CDP） |

所有写操作都需要**二次确认**弹窗，显示完整文件名和大小。

## 快速开始

环境：Python 3.8+（仅标准库）+ Node.js 22+（仅抓 Cookie 时用）。

### 1. 抓取登录 Cookie

启动带调试端口的 Chrome/Edge（必须用**非默认** user-data-dir，否则浏览器会禁用 CDP）：

```bash
msedge.exe --remote-debugging-port=9222 --remote-allow-origins=* --user-data-dir="C:\Users\<你>\.cdp-edge-profile" --no-first-run --no-default-browser-check
```

在这个浏览器里打开 <https://pan.quark.cn> 并确认已登录，然后在项目目录执行：

```bash
python _cdp_cookies2.py
```

看到 `SAVED` 即成功。Cookie 会保存到 `_probe_out/quark_cookies.json`（**已在 .gitignore 中排除，不会入库**）。

### 2. 登录（手机号验证码，无需 APP）

网页底部「登录管理」面板支持直接导入 Cookie，不装客户端、不扫码、不用 CDP：

1. 浏览器打开 <https://pan.quark.cn> → 登录 → 选**手机号 + 验证码**
2. 登录成功后按 **F12** → Network → 刷新页面
3. 点任意 quark.cn 请求 → Headers → 复制 **Cookie:** 后的完整值
4. 粘到网页文本框 → 「导入并保存」（会先实际调 API 验证，通过才替换）

也支持 CDP 抓取的 JSON 数组格式，或 `curl -H "cookie:..."` 里的值。

### 3. 启动工具

```bash
python quark_web.py
```

浏览器打开 <http://127.0.0.1:8790/>。首次打开自动读缓存清单（秒开），想拿最新列表点右上角「刷新清单」（会并发重扫全盘）。

## 目录结构

```
QuarkPanTool-WB/
├── quark_web.py          # 本地 HTTP 服务（后端 + 管理 API + 上传 API）
├── quark_web.html        # 网页界面（前端，零依赖单页）
├── quark_core.py         # 核心：扫描/下载/管理/上传，全盘审计日志
├── _quark_auth.py        # 带 Cookie 的 API 会话（占位 PWD，需按需填）
├── _cdp_cookies2.py      # 从本地浏览器 CDP 会话提取 Cookie（可选）
├── quark_login.py        # 登录态管理：Cookie 解析/验证/原子保存
└── README.md
```

## 已知限制与踩坑

- **限速由账号等级决定**：免费账号单线程约 2–4 MB/s，本工具不绕过限速；短时间频繁下载大文件会触发夸克「热源保护」反而降级。
- **容量限制是账号级**：上传前服务端检查剩余空间，超限会返回 `32003 capacity limit`，秒传路径也一样被拒。网页端/客户端/本工具都一样。
- **系统创建文件夹不可移入**：如「我的备份」，夸克返回 `23027`，属服务端限制。
- **彻底删除不可恢复**：回收站内的「彻底删除」是永久操作，请确认清楚。
- **回收站恢复接口未接入**：开源实现里没有公开参数，需要在网页端实际点一次「还原」后抓包补充。
- **Cookie 有效期约一周**：`__pugs` 最先过期，建议每周重新登录导入一次。页面会提示登录态失效。
- **手机号直登 API 不可行**：走私有加密协议（设备指纹 + 动态签名），`uop.quark.cn/cas/ajax/sendSmsCode` 是空壳端点。所以采用「网页手机号登录 + 导入 Cookie」的半自动方式，零依赖且最稳。
- **CDP 端口**：Chrome/Edge 用 `9222`；其他浏览器（如 Tabbit）可能是 `9223`，按实际改 `_cdp_cookies2.py` 里的端口。

## 接口说明（供二次开发）

核心模块 `quark_core.py` 提供以下能力，均可单独调用：

```python
import quark_core as C

items = C.scan_all()                        # 全盘扫描（有缓存）
C.get_download(fid)                         # 下载直链
C.delete_files([fid])                       # 软删除 → 回收站
C.rename_file(fid, '新名字')                 # 重命名
C.move_files([fid], target_pdir)            # 移动
C.mkdir('0', '新目录')                       # 建文件夹
C.recycle_list()                            # 回收站列表
C.upload_file(r'D:\file.zip', '0')          # 上传（OSS 分片）
C.read_log()                                # 审计日志
```

上传五步：`file/upload/pre` → `file/update/hash`（秒传）→ `file/upload/auth` + OSS `PUT`（分片）→ OSS `POST` 合并 → `file/upload/finish`。OSS V1 签名串的格式与换行必须与服务端严格一致，参考 OpenList `drivers/quark_uc/util.go`。

## License

MIT（可按需修改）。使用本工具请遵守夸克网盘的服务条款，仅用于个人合法用途。
