# 武城二中 · Lumio 平台接入与联机部署指南

本文面向作者（`wucheng-ethan`），说明当前单文件 `index.html` 的 Lumio SDK 接入方式、联机桥接接口、后续多人服务端部署契约，以及 Lumio ZIP 打包校验流程。

---

## 一、Lumio SDK 接入概览

- **单文件零构建**：`index.html` 保持单文件零打包结构，通过 `<script id="wuchengLumioSdk" type="module">` 引用官方 CDN ESM：
  ```js
  import { connectLumioFromLaunch } from 'https://lumiogames.cn/sdk/v2.12.0/index.js';
  ```
  > 切勿在代码字符串、模板字面量、注释或 `fetch()` 中再次出现该 SDK URL，否则会触发平台静态扫描 `network.undeclared_origin`。
- **自动降级**：在本地文件、GitHub Pages 或独立网页打开时，`connectLumioFromLaunch()` 失败会被静默捕获，游戏照常使用本机 `localStorage` 运行，无控制台报错。
- **无需 `lumio-bootstrap.js`**：SDK `v2.12.0` 已内置下载进度与页面错误上报，ZIP 内禁止放入 `lumio-bootstrap.js`。
- **已接入能力**（对应 `lumio.json`）：
  1. `identity.basic` + `identity.profile`：读取平台登录态（`signedIn`）与本游戏内稳定玩家 ID（`gp_...`）；已登录时自动读取/申请昵称与头像，并仅在玩家未主动编辑本地昵称时同步到 `rpState.name`；游客模式可正常游玩且不崩溃。
  2. `save`（槽位 `resident`）：将 `rpState`（`id`、`name`、`style`、`money`、`xp`、`energy`、`step`、`date`、`daily`、`done`、`book`、`spot`、`registeredOn`）与天气/音效设置防抖同步至 Lumio 云存档，使用 `expectedRevision` 乐观锁；遇到 `value.conflict` 时按进度单调保留策略（印章/经验/武城币不回退）合并后重试，绝不静默覆盖更新的云端进度。
  3. `achievement`：绑定全部 6 个校园印章成就（`stamp_gate`、`stamp_axis`、`stamp_office`、`stamp_food`、`stamp_gym`、`stamp_all_five`），获得新印章或载入已有印章时幂等解锁。

---

## 二、`window.WuchengLumio` 联机桥接接口

`index.html` 已暴露只读全局对象 `window.WuchengLumio`，后续接入多人联机客户端时可直接复用：

| 属性 / 方法 | 返回值 / 说明 |
| :--- | :--- |
| `wsOrigin` | `'https://lumio-ws.lumiogames.cn/g/wucheng'`（HTTP API 基准地址；`--no-network` 打包模式为空字符串） |
| `wsUrl` | `'wss://lumio-ws.lumiogames.cn/g/wucheng/ws'`（WebSocket 入口地址） |
| `ready` | `Promise<State>`，SDK 初始化与首次云端同步结束后 resolve（永不 reject） |
| `isConnected()` | 是否已连接 Lumio 平台桥接 |
| `isSignedIn()` | 当前玩家是否已登录 Lumio（`false` 表示游客或独立网页） |
| `getPlayerIdentity()` | 返回只读身份快照：`{ mode, signedIn, playerId, nickname, avatarUrl, profileGrant, residentId, residentName }` |
| `requestProfile()` | 主动请求平台资料授权（返回 `GamePlayer \| null`） |
| `getPlayers(playerIds)` | 批量查询同房间其他玩家的昵称与头像（单批最多 50 个 `gp_...`） |
| `syncSave()` | 立即触发一次云存档同步 |
| `sdk` | 底层 `LumioSdk` 实例（独立网页打开时为 `null`） |

客户端联机示例：

```js
const bridge = window.WuchengLumio;
await bridge.ready;

const me = bridge.getPlayerIdentity();
// me.playerId: Lumio 平台内为 'gp_...'，独立网页时为 null（可回退 me.residentId）
if (bridge.wsUrl) {
  const ws = new WebSocket(bridge.wsUrl);
  ws.addEventListener('open', () => {
    ws.send(JSON.stringify({
      type: 'hello',
      playerId: me.playerId || ('local_' + me.residentId),
      name: me.residentName || me.nickname,
    }));
  });
}
```

---

## 三、多人联机后端部署契约（`lumio-toy-nb`）

后续请将多人联机后端放在仓库根目录下的 **`server/`** 目录中（不会被 `scripts/package-lumio.py` 打入前端 ZIP）。我们将部署到 `lumio-toy-nb` 节点，并由边缘 Caddy 挂载到 `lumio-ws.lumiogames.cn`。

### 3.1 必须满足的服务接口与环境变量

| 项目 | 约定 |
| :--- | :--- |
| **代码目录** | `server/`（推荐提供 `Dockerfile` 或 `package.json` 启动脚本） |
| **监听端口** | 读取环境变量 `PORT`（默认可回退 `8701`），监听 `0.0.0.0:${PORT}` |
| **CORS / Origin 白名单** | 读取环境变量 `ALLOWED_ORIGINS`（逗号分隔），校验 HTTP CORS 与 WebSocket `Origin` 请求头；生产需放行游戏沙箱域 `https://<gameKey>.lumiogame.com` |
| **健康检查** | 必须提供 `GET /healthz`，返回 HTTP `200`（例如 `{"ok":true}`） |
| **路径前缀剥离** | 网关使用 `handle_path /g/wucheng/*` 转发并**自动剥离 `/g/wucheng` 前缀**：后端路由应直接注册 `/ws`、`/healthz`、`/api/...`，**不要**在后端代码里再硬编码 `/g/wucheng` |
| **客户端公网地址** | WebSocket：`wss://lumio-ws.lumiogames.cn/g/wucheng/ws`<br>HTTP：`https://lumio-ws.lumiogames.cn/g/wucheng/...` |
| **安全与可观测约定** | 边缘网关会直接拦截 `/metrics`（返回 `403`）并在日志中脱敏 `token`/`ticket` 参数；建议鉴权信息优先放在 WebSocket 首帧消息中，而非 URL Query |

### 3.2 `lumio.json` 网络声明

`lumio.json` 已声明：

```json
"network": {
  "connect": [
    "https://lumio-ws.lumiogames.cn",
    "wss://lumio-ws.lumiogames.cn"
  ]
}
```

> Lumio 平台的 `network.connect` 只允许精确的 `https://` / `wss://` Origin（不含路径），浏览器 CSP `connect-src` 会自动放行该源下 `/g/wucheng/*` 的 HTTP 与 WebSocket 请求。

---

## 四、「武城拾景」与 Lumio 平台 CSP 说明

- Lumio Platform 托管页面强制下发 CSP **`frame-src 'none'`**，因此「武城拾景」当前使用的 `<iframe id="lensFrame" srcdoc="...">` 在 Lumio 平台游玩页内会被浏览器拦截（本地直接打开 `index.html` 或独立网页不受影响）。
- `lumio.json` 已配置 `"sandbox": ["allow-downloads"]`，保留了拍照保存及本地导出下载能力。
- 如果后续需要在 Lumio 平台内启用「武城拾景」，建议将其改为同文档 `<dialog>` / `<div>` 容器直接渲染，不再通过 `<iframe srcdoc>` 加载子文档。

---

## 五、打包与校验命令

在仓库根目录执行：

```bash
# 标准打包（含 lumio-ws.lumiogames.cn 网络声明，输出 wangshang-wucheng-lumio.zip）
python3 scripts/package-lumio.py

# 临时单机打包（network.connect=[]，适合在平台 WS 白名单发布前提前提审单机版）
python3 scripts/package-lumio.py --no-network
```

脚本会自动执行以下检查并输出文件清单与 SHA-256：
- 仅将根目录 `index.html` 与 `lumio.json` 打包至 ZIP 顶层（不含嵌套目录、`server/`、`scripts/`、`DEPLOY.md`、`.git` 或 `lumio-bootstrap.js`）。
- 校验无 BOM UTF-8、合法文件名、无 `eval`/`new Function`、无根路径 `/...` 引用、合法 `lumio.json` 结构与精确 `https://`/`wss://` Origin、以及唯一合规的 SDK CDN 模块导入。
