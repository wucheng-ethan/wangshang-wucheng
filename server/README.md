# 网上武城联机后端
零依赖 Node.js WebSocket 服务，按 DEPLOY.md 契约：PORT 环境变量、ALLOWED_ORIGINS 白名单、GET /healthz、路由 /ws（网关剥离 /g/wucheng 前缀）。
协议：首帧 hello {playerId,name} -> welcome {id,online,peers}；state {x,y,z,ry,mode:walk|drive|fly} 广播；chat {text} 限频 800ms、120 字；join/leave 通知；ping->pong。60 秒无消息断开。
本地：node server.js
