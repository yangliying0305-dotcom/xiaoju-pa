# 顾问助理 · 调试台

一个跑在自己电脑上的演示环境：仿企业微信的界面，后面接着一个真的 Agent（顾问助理）。
你可以当顾问吩咐它，也可以替学生、家长发一句话，然后看它读了什么、改了哪张客户卡、守门拦了什么、最后顾问会看到什么。

- 界面和数据是模拟的，不会真的发给任何人。
- 助理的判断是真的：每句话都会调一次模型，等一两分钟。

## 你需要准备

| 东西 | 说明 |
|---|---|
| OrbStack | Mac 上跑容器的软件，助理就跑在它里面。去 orbstack.dev 下载，拖进“应用程序”后打开，等菜单栏图标显示 Running。装好后 `docker`、`docker compose` 命令照常用 |
| agentbox 镜像 | 在本机构建一次，见下面第 1 步 |
| 一个模型的 key | 走 Anthropic 兼容接口的都行（我们用的是 Kimi）。地址、key、模型名找负责人要 |
| Python 3.10 以上 | 调试台只用标准库，不用装依赖 |

## 第一次搭起来

下面的命令都从仓库根目录开始。

> 电脑上如果还装着 Docker Desktop，不要和 OrbStack 同时开，两个会抢 8080 端口。跑 `docker context show`，显示 `orbstack` 就说明现在用的是 OrbStack。

**1. 构建 agentbox 镜像（只需一次，比较久）**

```bash
git clone https://github.com/chinayin/agentbox.git ~/agentbox
```
```bash
cd ~/agentbox && make image-claude
```

跑完 `docker images` 里能看到 `agentbox  dev` 就行。

**2. 填模型的 key**

```bash
cd agentbox-local && cp env.example env && chmod 600 env
```

打开 `agentbox-local/env` 改三处：`API_TOKEN` 随便换一串；`ANTHROPIC_AUTH_TOKEN` 填 key；三个模型名填同一个。
用公司网关的话把 `ANTHROPIC_BASE_URL` 也换掉。**`env` 不要提交、不要发给别人**（仓库已经忽略它）。

**3. 测一下模型通不通**

```bash
cd agentbox-local && ./检查Kimi.sh
```

看到 ✅ 再往下。地址或 key 不对时助理会一直卡着不报错，所以先在这里查清楚。

**4. 启动助理**

```bash
cd agentbox-local && docker compose up -d
```

**5. 启动调试台**

```bash
cd 调试台 && python3 server.py
```

浏览器打开 http://127.0.0.1:8791 。第一次启动会自动建一份“自由试玩”的模拟数据。
端口被占了就换一个：`CONSOLE_PORT=8792 python3 server.py`。

界面怎么看、演示时怎么走、有哪些值得试的，见 [调试台/说明.md](调试台/说明.md)。

## 目录

| 目录 | 是什么 |
|---|---|
| `调试台/` | 网页和它的小后台。`index.html` 是企微样式，`详细版.html` 是把细节全铺开的版本 |
| `agentbox-local/` | 助理容器的配置：`docker-compose.yaml`、`config.toml`、权限、入职手册、skill 和子任务定义（`claude/`） |
| `上下文包/` | 入职手册（`AGENTS.md`）、5 个 skill 和子任务定义（`agents/`）的原稿。改完跑 `agentbox-local/同步上下文包.sh` 再重启容器 |
| `mcp/` | 助理用的工具：客户卡、业务工具、草稿；`gate/` 是守门规则，`pump/` 是收件箱和定时器 |
| `测试用例/` | 102 条用例表；`跑用例/` 里是核心 20 条的模拟数据和批量跑的脚本。调试台的“场景”就是这 20 条 |
| `方案/` | 还没落地的方案。`模型分档方案.md`：哪一步用好模型、哪一步用便宜的，不换模型也能省的地方，以及给 1000 个顾问用要怎么降本（未实测） |

## 它是怎么连起来的

```
网页（调试台/index.html）
   │  每 2 秒问一次状态；发送、播放、拨时间
   ▼
调试台后台（调试台/server.py，本机 8791）
   │  把你发的话写进收件箱，一条一条派给助理
   ▼
助理（agentbox 容器，本机 8080）──► 工具（mcp/）──► 守门（mcp/gate）──► 推送规则 ──► 决定记录
   │
   └── 都读写同一个库：agentbox-local/data/consultant.db
```

## 要知道的

- 一次只处理一件事，别的会排队。同一位学生连着发几条会合成一轮：发完先等 8 秒，等他说完再叫醒助理。
- 调试台和 `测试用例/跑用例/run.py` 用同一个库，不要同时用，会互相冲掉数据。
- 库和 `env` 都不在仓库里。想回到初始状态，点界面上的“重新开始”。
- 客户、房源、活动、价格全是虚构的。不要往这个仓库里放真实的聊天记录或客户信息。
- 电脑合上或者容器停了，助理就不在了。
